"""Private transport primitives shared by observational commands."""

from __future__ import annotations

import subprocess  # nosec B404
from typing import TYPE_CHECKING, Any


if TYPE_CHECKING:
    from collections.abc import Callable, Iterable


DETAILED_METRIC_FAMILIES = (
    "queue_coarse_metrics",
    "queue_consumer_count",
    "queue_delivery_metrics",
    "queue_exchange_metrics",
)


def rabbitmq_detailed_metrics(
    request_get: Callable[..., Any],
    base_url: str,
    queue_pattern: str,
) -> str:
    """Fetch the unauthenticated rabbitmq_prometheus per-queue families as exposition text."""
    response = request_get(
        f"{base_url}/metrics/detailed",
        params=[("family", family) for family in DETAILED_METRIC_FAMILIES] + [("queue", queue_pattern)],
        timeout=10,
    )
    response.raise_for_status()
    text: str = response.text
    return text


class DockerUnavailableError(OSError):
    """The Docker CLI cannot be started (not installed, or not executable)."""


class ObservationError(Exception):
    """A command could not observe its target; the message is the cause and is safe to print."""


_MAX_CAUSE_LENGTH = 300


def _clip(text: str, redact: Iterable[str]) -> str:
    for secret in redact:
        if secret:
            text = text.replace(secret, "***")
    return text if len(text) <= _MAX_CAUSE_LENGTH else text[: _MAX_CAUSE_LENGTH - 3] + "..."


def _argument_text(argument: object) -> str:
    text = str(argument).strip()
    if not text and isinstance(argument, BaseException):
        # pika's connector errors have no text and keep the socket error in their repr.
        text = repr(argument).strip()
    return text


def describe_error(error: BaseException, redact: Iterable[str] = ()) -> str:
    """Name an exception and its cause, never an empty string.

    Some exceptions carry no text: pika's ``AMQPConnectionError`` for a refused port has
    ``str(error) == ""`` and wraps a connector error whose only description is its repr. The
    type name is always shown, followed by the text, or by the arguments (an exception
    argument without text by its repr) when the text is empty. Each string in ``redact`` is
    replaced with ``***``.
    """
    text = str(error).strip()
    if not text:
        text = "; ".join(part for part in (_argument_text(arg) for arg in error.args) if part)
    name = type(error).__name__
    return _clip(f"{name}: {text}" if text else name, redact)


def _is_warning(line: str) -> bool:
    # Docker Compose prints warnings (unset variables, obsolete keys) before the real error.
    return line.startswith("WARN[") or "level=warning" in line


def command_failure(
    error: subprocess.CalledProcessError | subprocess.TimeoutExpired,
    redact: Iterable[str] = (),
) -> str:
    """Describe a failed bounded command by the first line of its stderr.

    Compose warning lines are skipped when a later line says what failed. Without any
    stderr, the exit status (or the timeout) is reported instead.
    """
    if isinstance(error, subprocess.TimeoutExpired):
        return f"timed out after {error.timeout:g} seconds"
    stderr = error.stderr
    if isinstance(stderr, bytes):
        stderr = stderr.decode("utf-8", errors="replace")
    lines = [line.strip() for line in (stderr if isinstance(stderr, str) else "").splitlines() if line.strip()]
    line = next((line for line in lines if not _is_warning(line)), lines[0] if lines else "")
    return _clip(line, redact) if line else f"exit status {error.returncode}"


def docker_run(run: Callable[..., Any], arguments: list[str], **kwargs: Any) -> Any:
    """Run one ``docker`` invocation, converting a missing or unusable CLI into DockerUnavailableError."""
    try:
        return run(["docker", *arguments], **kwargs)
    except FileNotFoundError as error:
        raise DockerUnavailableError("Docker CLI not found on PATH") from error
    except PermissionError as error:
        raise DockerUnavailableError("Docker CLI is not executable") from error


def docker_exec_output(
    run: Callable[..., Any],
    container: str,
    *arguments: str,
) -> str:
    """Run one bounded command inside a named container and return stdout."""
    result = docker_run(
        run,
        ["exec", container, *arguments],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    output: str = result.stdout
    return output


def docker_compose_output(
    run: Callable[..., Any],
    *arguments: str,
) -> str:
    """Run one bounded Docker Compose observation and return stdout."""
    result = docker_run(
        run,
        ["compose", *arguments],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    output: str = result.stdout
    return output
