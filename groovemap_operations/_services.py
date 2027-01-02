"""What Docker Compose says about each service's container, shared by the log-reading commands."""

from __future__ import annotations

import json
import subprocess  # nosec B404
from typing import Any

from groovemap_operations._deployment import services_are_default
from groovemap_operations._transport import DockerUnavailableError, ObservationError, command_failure, docker_compose_output


NO_CONTAINER = "no container"
NOT_ENABLED = "not enabled in this Compose project"


def parse_compose_ps(output: str) -> list[dict[str, Any]]:
    """Parse ``docker compose ps --format json`` output (a JSON array, or one object per line)."""
    output = output.strip()
    try:
        rows: list[dict[str, Any]] = (
            json.loads(output) if output.startswith("[") else [json.loads(line) for line in output.split("\n") if line.strip()]
        )
    except ValueError as e:
        raise ObservationError(f"unreadable docker compose ps output ({type(e).__name__})") from e
    return rows


def service_states(containers: list[dict[str, Any]]) -> dict[str, str]:
    """Map each service that has a container to ``running``, or else to its Docker state."""
    states: dict[str, str] = {}
    for container in containers:
        service = container.get("Service")
        if not isinstance(service, str):
            continue
        state = str(container.get("State") or "unknown").lower()
        if states.get(service) != "running":
            states[service] = state
    return states


def compose_service_states() -> dict[str, str]:
    """Read every container of the Compose project, stopped ones included, in one call.

    Raises ObservationError (Docker's first stderr line) when Compose cannot be read and
    DockerUnavailableError when the Docker CLI cannot run.
    """
    try:
        output = docker_compose_output(subprocess.run, "ps", "-a", "--format", "json")
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
        raise ObservationError(command_failure(e)) from e
    return service_states(parse_compose_ps(output))


def enabled_services() -> set[str] | None:
    """Return the service names this Compose project enables, or None when they cannot be read.

    ``docker compose config --services`` prints only names, and leaves out services behind a
    profile that is switched off. Only stdout is used, and only as names: the rendered
    configuration and Compose's warnings can hold values and are never printed.
    """
    try:
        output = docker_compose_output(subprocess.run, "config", "--services")
    except subprocess.CalledProcessError, subprocess.TimeoutExpired, DockerUnavailableError:
        return None
    return {line.strip() for line in output.splitlines() if line.strip()}


def not_enabled_defaults(services: list[str], states: dict[str, str]) -> set[str]:
    """Return default services without a container that this project has chosen not to enable.

    Only for the default list (``GROOVEMAP_SERVICES`` unset): a Discogs-only install leaves the
    MusicBrainz services behind an optional Compose profile. A service named in
    ``GROOVEMAP_SERVICES``, one that is enabled but has no container, and every service when no
    default service is enabled at all (a wrong project or directory), are not in this set, so
    they stay failures. When the enabled list cannot be read the answer is the strict one.
    """
    if not services_are_default():
        return set()
    missing = [service for service in services if service not in states]
    if not missing:
        return set()
    enabled = enabled_services()
    if enabled is None or not enabled.intersection(services):
        return set()
    return {service for service in missing if service not in enabled}


def describe_state(state: str | None) -> str | None:
    """Return None for a running service, else the words to print for it."""
    if state is None:
        return NO_CONTAINER
    if state == "running":
        return None
    return f"not running ({state})"
