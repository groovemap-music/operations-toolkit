#!/usr/bin/env python3

import json
import os
import subprocess  # nosec B404
import sys
import urllib.parse
from typing import TYPE_CHECKING, Any

import requests

from groovemap_operations import _logscan, _services, queue_metrics
from groovemap_operations._cli import build_parser, interruptible
from groovemap_operations._deployment import ConfigurationError, log_services, neo4j_container, postgres_container
from groovemap_operations._terminal import mark
from groovemap_operations._transport import DockerUnavailableError, ObservationError, command_failure, docker_compose_output, docker_run
from groovemap_operations.catalog_contract import DISCOGS_EXCHANGE_PREFIX, MUSICBRAINZ_EXCHANGE_PREFIX
from groovemap_operations.secrets import get_secret, redact_secrets


if TYPE_CHECKING:
    from collections.abc import Callable


# Every collector below returns what it observed or raises: DockerUnavailableError when the
# Docker CLI cannot run, ObservationError (whose text is the cause) when the target could not
# be read. A failure is never returned as an empty result.


def get_docker_stats() -> list[dict[str, Any]]:
    """Get the Compose project's containers, stopped ones included; an empty list means it has none."""
    try:
        output = docker_compose_output(subprocess.run, "ps", "-a", "--format", "json").strip()
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
        raise ObservationError(command_failure(e)) from e
    try:
        containers: list[dict[str, Any]] = json.loads(output) if output.startswith("[") else [json.loads(line) for line in output.split("\n") if line]
    except ValueError as e:
        raise ObservationError(f"unreadable docker compose ps output ({type(e).__name__})") from e
    return containers


def get_queue_stats(base_url: str | None = None) -> list[dict[str, Any]]:
    """Fetch queue statistics from the RabbitMQ Prometheus endpoint; an empty list means no queues."""
    base_url = base_url or queue_metrics.prometheus_url()
    try:
        return queue_metrics.fetch_queue_metrics(base_url)
    except requests.RequestException as e:
        raise ObservationError(queue_metrics.describe_request_error(e, base_url)) from e


def get_service_logs(service: str, lines: int = 20) -> str:
    """Get recent logs from a service."""
    try:
        return docker_compose_output(subprocess.run, "logs", service, f"--tail={lines}")
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
        raise ObservationError(command_failure(e)) from e


def _cypher_shell(container: str, query: str, env: dict[str, str]) -> str:
    """Run one bounded cypher-shell statement in the Neo4j container and return stdout."""
    result = docker_run(
        subprocess.run,
        [
            "exec",
            "-e",
            "NEO4J_USERNAME",
            "-e",
            "NEO4J_PASSWORD",
            container,
            "cypher-shell",
            "--access-mode",
            "read",
            "--format",
            "plain",
            query,
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
        env=env,
    )
    stdout: str = result.stdout
    return stdout


def _quote_identifier(name: str) -> str:
    """Backtick-quote a Cypher label so any name from the database is safe to embed."""
    return "`" + name.replace("`", "``") + "`"


def _string_literal(value: str) -> str:
    """Render a single-quoted Cypher string literal."""
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


# Label names are percent-encoded (UTF-8 bytes) before they reach the output, so every label is exactly
# one line that a reader can invert. cypher-shell prints newlines, tabs, control characters and the
# Unicode line separators raw, and escapes only the double quote. Encoded: "%" (the escape character
# itself), backslash, double quote, C0 controls, DEL, and the separators Python's splitlines() breaks on.
_ENCODED_CHARS: list[tuple[str, str]] = [
    (char, "".join(f"%{byte:02X}" for byte in char.encode("utf-8")))
    for char in ["%", "\\", '"', *map(chr, [*range(0x20), 0x7F, 0x85, 0x2028, 0x2029])]
]
_ENCODED_BY_CHAR = dict(_ENCODED_CHARS)


def _encode_label(label: str) -> str:
    """Percent-encode a label name for one-line display and reversible parsing."""
    return "".join(_ENCODED_BY_CHAR.get(char, char) for char in label)


def _decode_label(encoded: str) -> str:
    """Invert ``_encode_label``: every ``%`` in an encoded name starts a UTF-8 byte escape."""
    return urllib.parse.unquote(encoded, errors="strict")


def _labels_query() -> str:
    """Return every label, encoded in Cypher so each one is a single output line."""
    expression = "label"
    for char, encoded in _ENCODED_CHARS:
        expression = f"replace({expression}, {_unicode_literal(char)}, {_string_literal(encoded)})"
    return f"CALL db.labels() YIELD label RETURN {expression} AS label"


def _unicode_literal(char: str) -> str:
    """Render a one-character Cypher string literal. A backslash uses ``\\\\``: ``\\u005c`` breaks the lexer."""
    if char == "\\":
        return "'\\\\'"
    return f"'\\u{ord(char):04x}'"


def _parse_labels(output: str) -> list[str]:
    """Parse the single-column plain-format ``db.labels()`` result, skipping the header row."""
    labels = []
    # Split on "\n" only: str.splitlines() also breaks on U+2028 and other separators in label names.
    for line in output.split("\n")[1:]:
        value = line.strip()
        if len(value) >= 2 and value.startswith('"') and value.endswith('"'):
            labels.append(_decode_label(value[1:-1]))
    return labels


def build_node_count_query(labels: list[str]) -> str:
    """Build a per-label node count that Neo4j answers from the count store.

    ``MATCH (n) RETURN labels(n)[0], count(n)`` reads every node. A ``count(n)`` that is alone in
    its RETURN is planned as ``NodeCountFromCountStore`` (one database hit per label), so each
    label gets its own ``CALL () { MATCH (n:L) RETURN count(n) }`` branch; the label name is
    projected outside the subquery so it does not demote the plan to a scan.
    """
    branches = [
        f"CALL () {{ MATCH (n:{_quote_identifier(label)}) RETURN count(n) AS count }} RETURN {_string_literal(_encode_label(label))} AS label, count"
        for label in labels
    ]
    return "CALL () { " + " UNION ALL ".join(branches) + " } RETURN label, count ORDER BY count DESC LIMIT 10"


def check_neo4j_status() -> str:
    """Check Neo4j database status with count-store reads, never a full node scan."""
    container = _configured(neo4j_container)
    neo4j_username = os.environ.get("NEO4J_USERNAME", "neo4j")
    try:
        neo4j_password = get_secret("NEO4J_PASSWORD", "")
    except ValueError as e:  # an unreadable NEO4J_PASSWORD_FILE
        raise ObservationError(str(e)) from e
    env = os.environ.copy()
    env["NEO4J_USERNAME"] = neo4j_username
    env["NEO4J_PASSWORD"] = neo4j_password
    try:
        labels = _parse_labels(_cypher_shell(container, _labels_query(), env))
        if not labels:
            return "label, count\n"
        return _cypher_shell(container, build_node_count_query(labels), env)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
        raise ObservationError(command_failure(e, redact=[neo4j_password])) from e


def check_postgres_status() -> str:
    """Check PostgreSQL database status."""
    container = _configured(postgres_container)
    try:
        result = docker_run(
            subprocess.run,
            [
                "exec",
                container,
                "psql",
                "-U",
                os.environ.get("POSTGRES_USERNAME", "groovemap"),
                "-d",
                os.environ.get("POSTGRES_DATABASE", "groovemap"),
                "-c",
                "SELECT relname, pg_size_pretty(pg_relation_size(relid)) as size, n_live_tup as rows FROM pg_stat_user_tables ORDER BY n_live_tup DESC LIMIT 10;",
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=60,
        )
        stdout: str = result.stdout
        return stdout
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
        raise ObservationError(command_failure(e)) from e


def _configured(setting: Callable[[], str]) -> str:
    """Read one deployment setting, reporting an unusable value as this section's failure."""
    try:
        return setting()
    except ConfigurationError as e:
        raise ObservationError(str(e)) from e


def _observe[T](collect: Callable[[], T]) -> tuple[T | None, str | None]:
    """Run one collector and return (result, None), or (None, the line explaining the failure)."""
    try:
        return collect(), None
    except DockerUnavailableError as e:
        return None, f"Docker unavailable: {e}"
    except ObservationError as e:
        return None, str(e)


def monitor_system() -> int:
    """Print a snapshot of the whole system.

    Returns 0 when every section was observed and 1 when any could not be, so a missing
    Compose project or an unreachable database never reads as a healthy run.
    """
    unobserved: list[str] = []

    print("System Monitor for GrooveMap")
    print("=" * 80)

    print(f"\n{mark('📦')}Docker Container Status:")
    print("-" * 40)
    containers, problem = _observe(get_docker_stats)
    if containers is None:
        unobserved.append("containers")
        print(f"  {_unavailable('Unable to fetch container status', problem)}")
    elif not containers:
        print("  No containers in the Compose project")
    else:
        for container in containers:
            health = container.get("Health", "N/A")
            status = container.get("State", "unknown")
            name = container.get("Name", "unknown")
            print(f"  {name:<30} Status: {status:<15} Health: {health}")

    print(f"\n{mark('📬')}RabbitMQ Queue Status:")
    print("-" * 40)
    queues, problem = _observe(get_queue_stats)
    # An empty list is a successful 200 response from a broker with no queues declared yet
    # and must not be conflated with a fetch failure. This mirrors monitor_queues.py.
    if queues is None:
        unobserved.append("RabbitMQ queues")
        print(f"  Unable to fetch queue data: {problem}")
    elif not queues:
        print("  No queues declared yet")
    else:
        total_messages = 0
        for queue in queues:
            # The broker-side queue regex already selects the contract prefixes. Shorten
            # for display using the env-derived prefixes, not hardcoded literals.
            name = queue["name"].replace(f"{DISCOGS_EXCHANGE_PREFIX}-", "").replace(f"{MUSICBRAINZ_EXCHANGE_PREFIX}-", "mb-")
            ready = queue.get("messages_ready", 0)
            unacked = queue.get("messages_unacknowledged", 0)
            total = queue.get("messages", 0)
            total_messages += total
            print(f"  {name:<30} Ready: {ready:<8} Unacked: {unacked:<8} Total: {total}")
        print(f"\n  Total messages: {total_messages}")

    print(f"\n{mark('🔷')}Neo4j Database Status:")
    print("-" * 40)
    neo4j_status, problem = _observe(check_neo4j_status)
    if neo4j_status is None:
        unobserved.append("Neo4j")
        print(f"  {_unavailable('Unable to query Neo4j', problem)}")
    else:
        print(neo4j_status)

    print(f"\n{mark('🐘')}PostgreSQL Database Status:")
    print("-" * 40)
    postgres_status, problem = _observe(check_postgres_status)
    if postgres_status is None:
        unobserved.append("PostgreSQL")
        print(f"  {_unavailable('Unable to query PostgreSQL', problem)}")
    else:
        print(postgres_status)

    print(f"\n{mark('⚠️')}Recent Errors (last 50 lines):")
    print("-" * 40)
    error_found = False
    unreadable: list[str] = []
    not_running: list[str] = []
    clean: list[str] = []
    try:
        services = log_services()
    except ConfigurationError as e:
        print(f"  Unable to read service logs: {e}")
        services = []
        unobserved.append("service logs")
    states = _services.service_states(containers) if containers is not None else None
    not_enabled = _services.not_enabled_defaults(services, states) if states is not None else set()
    for service in services:
        if service in not_enabled:
            print(f"\n  {service}: {_services.NOT_ENABLED}")
            continue
        if states is not None:
            problem_text = _services.describe_state(states.get(service))
            if problem_text is not None:
                not_running.append(service)
                print(f"\n  {service}: {problem_text}")
                if service not in states:
                    continue  # no container, so there are no logs to read
        try:
            logs = get_service_logs(service, 50)
        except DockerUnavailableError as e:
            print(f"  Docker unavailable: {e}")
            unreadable = services
            clean.clear()
            break
        except ObservationError as e:
            unreadable.append(service)
            print(f"\n  {service}: could not read logs: {e}")
            continue
        errors = [redact_secrets(line) for line in logs.split("\n") if _logscan.is_error_line(line)]
        if not errors and service not in not_running:
            clean.append(service)
        if errors:
            error_found = True
            print(f"\n  {service}:")
            for error in errors[-5:]:  # Show last 5 errors
                print(f"    {error[:100]}{'...' if len(error) > 100 else ''}")

    if unreadable:
        unobserved.append(f"logs of {len(unreadable)} of {len(services)} services")
    if not_running:
        unobserved.append(f"{len(not_running)} of {len(services)} services not running ({', '.join(not_running)})")
    if clean and (unreadable or not_running):
        print(f"\n  Clean (no errors in the last 50 lines): {', '.join(clean)}")
    if services and not unreadable and not not_running and not error_found:
        print("  No recent errors found in service logs")

    print("\n" + "=" * 80)

    if unobserved:
        print(f"Error: could not observe {', '.join(unobserved)}", file=sys.stderr)
        return 1
    return 0


def _unavailable(heading: str, problem: str | None) -> str:
    # A missing Docker CLI is its own line, so it reads the same in every Docker-backed section.
    if problem is not None and problem.startswith("Docker unavailable:"):
        return problem
    return f"{heading}: {problem}"


@interruptible
def main() -> None:
    """Run the system monitor CLI; exit 1 when any section could not be observed, 130 on Ctrl+C."""
    build_parser(
        "groovemap-system-monitor", "Report container, queue, database and log health; exits 1 when any section cannot be observed."
    ).parse_args()
    try:  # a bad setting is a usage error (2), not a section that could not be observed (1)
        neo4j_container()
        postgres_container()
        log_services()
    except ConfigurationError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(2)
    sys.exit(monitor_system())


if __name__ == "__main__":
    main()
