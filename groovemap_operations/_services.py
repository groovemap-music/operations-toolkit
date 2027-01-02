"""What Docker Compose says about each service's container, shared by the log-reading commands."""

from __future__ import annotations

import json
import subprocess  # nosec B404
from typing import Any

from groovemap_operations._transport import ObservationError, command_failure, docker_compose_output


NO_CONTAINER = "no container"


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


def describe_state(state: str | None) -> str | None:
    """Return None for a running service, else the words to print for it."""
    if state is None:
        return NO_CONTAINER
    if state == "running":
        return None
    return f"not running ({state})"
