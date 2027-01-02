#!/usr/bin/env python3

import re
import subprocess  # nosec B404
import sys

from groovemap_operations import _logscan, _services
from groovemap_operations._cli import bounded_int, build_parser, interruptible
from groovemap_operations._deployment import ConfigurationError, log_services
from groovemap_operations._terminal import mark
from groovemap_operations._transport import DockerUnavailableError, ObservationError, command_failure, docker_compose_output
from groovemap_operations.secrets import redact_secrets


_TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?\s*(?:-\s*)?")


def strip_log_prefix(line: str) -> str:
    """Drop the Compose service prefix and the leading timestamp so identical messages group together."""
    line = _logscan.COMPOSE_PREFIX.sub("", line.strip(), count=1)
    return _TIMESTAMP.sub("", line, count=1).strip()


def check_service_errors(service: str, time_window: int = 60) -> list[str]:
    """Check for errors in service logs within the specified time window (minutes).

    Raises DockerUnavailableError when the Docker CLI cannot run, and ObservationError (with
    the first line of Docker's stderr) when the logs cannot be read, so a failed read is never
    counted as an error found in the logs.
    """
    try:
        logs = docker_compose_output(subprocess.run, "logs", service, f"--since={time_window}m")
        errors = []

        errors = [redact_secrets(strip_log_prefix(line)) for line in logs.split("\n") if _logscan.is_error_line(line)]

        return errors

    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
        raise ObservationError(command_failure(e)) from e


# One year: longer than any log retention, and far below the ~292-year limit of the duration
# Docker parses for --since, which would otherwise fail every service's log read.
MAX_MINUTES = 525_600


@interruptible
def main() -> None:
    parser = build_parser("groovemap-check-errors", "Scan the consumer and extractor service logs for errors (services: GROOVEMAP_SERVICES).")
    parser.add_argument(
        "minutes", nargs="?", type=bounded_int(MAX_MINUTES), default=60, help=f"time window in minutes, 1 to {MAX_MINUTES} (default: 60)"
    )
    time_window = parser.parse_args().minutes
    try:
        services = log_services()
    except ConfigurationError as e:  # a bad setting is a usage error, like a bad argument
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(2)
    try:
        unreadable = _run(services, time_window)
    except DockerUnavailableError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    if unreadable:
        print(
            f"Error: could not confirm {len(unreadable)} of {len(services)} services (no container, not running or logs unreadable): {', '.join(unreadable)}",
            file=sys.stderr,
        )
        sys.exit(1)


def _run(services: list[str], time_window: int) -> list[str]:
    """Print the report and return the services that have no container, are not running, or whose logs could not be read."""
    print(f"Checking for errors in the last {time_window} minutes...")
    print("=" * 80)

    total_errors = 0
    unreadable: list[str] = []

    # One read of every container, stopped ones included: a service with no container has no
    # logs, and Compose reports that the same way as an empty log.
    try:
        states: dict[str, str] | None = _services.compose_service_states()
        states_problem = ""
    except ObservationError as e:
        states, states_problem = None, str(e)

    not_enabled = _services.not_enabled_defaults(services, states) if states is not None else set()

    for service in services:
        print(f"\n{mark('📋')}{service.upper()}")
        print("-" * 40)

        if service in not_enabled:
            print(f"  {_services.NOT_ENABLED}")
            continue

        state_text = _services.describe_state(states.get(service)) if states is not None else None
        if states is None:
            unreadable.append(service)
            print(f"  ✗ Could not read logs: {states_problem}")
            continue
        if state_text is not None:
            unreadable.append(service)
            print(f"  ✗ {state_text}")
            if service not in states:
                continue  # no container, so there are no logs to read

        try:
            errors = check_service_errors(service, time_window)
        except ObservationError as e:
            if service not in unreadable:
                unreadable.append(service)
            print(f"  ✗ Could not read logs: {e}")
            continue

        if errors:
            error_counts: dict[str, int] = {}
            for error in errors:
                if "Failed to process" in error and "'id'" in error:
                    key = "Failed to process message: 'id'"
                elif "ERROR" in error:
                    match = re.search(r"\bERROR\b\s*-?\s*(.*?)$", error)
                    if match:
                        key = match.group(1)[:50] + "..." if len(match.group(1)) > 50 else match.group(1)
                    else:
                        key = error[:80] + "..." if len(error) > 80 else error
                else:
                    key = error[:80] + "..." if len(error) > 80 else error

                error_counts[key] = error_counts.get(key, 0) + 1

            for error_msg, count in sorted(error_counts.items(), key=lambda x: x[1], reverse=True):
                print(f"  • {error_msg} (x{count})")
                total_errors += count
        elif state_text is None:
            print(f"  {mark('✅')}No errors found")

    print("\n" + "=" * 80)
    if unreadable:
        print(
            f"Total errors found: {total_errors} ({len(unreadable)} of {len(services)} services not confirmed: no container, not running or logs unreadable)"
        )
    else:
        print(f"Total errors found: {total_errors}")

    if total_errors > 0:
        print(f"\n{mark('💡')}Tip: Use 'docker compose logs <service> --tail=100 | grep -A5 -B5 ERROR' for context")

    return unreadable


if __name__ == "__main__":
    main()
