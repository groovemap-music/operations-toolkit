"""Tests for groovemap_operations/_transport.py — the missing-Docker-CLI path and failure descriptions."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest

from groovemap_operations._transport import (
    DockerUnavailableError,
    command_failure,
    describe_error,
    docker_compose_output,
    docker_exec_output,
    docker_run,
)


if TYPE_CHECKING:
    from collections.abc import Callable


def _raising(error: OSError) -> MagicMock:
    return MagicMock(side_effect=error)


def test_docker_run_prefixes_docker_binary() -> None:
    run = MagicMock(return_value="ok")
    assert docker_run(run, ["ps"], timeout=1) == "ok"
    run.assert_called_once_with(["docker", "ps"], timeout=1)


def test_missing_cli_is_reported_as_docker_unavailable() -> None:
    with pytest.raises(DockerUnavailableError, match="Docker CLI not found on PATH"):
        docker_run(_raising(FileNotFoundError(2, "No such file", "docker")), ["ps"])


def test_unexecutable_cli_is_reported_as_docker_unavailable() -> None:
    with pytest.raises(DockerUnavailableError, match="not executable"):
        docker_run(_raising(PermissionError(13, "Permission denied", "docker")), ["ps"])


@pytest.mark.parametrize(
    "call",
    [
        lambda run: docker_exec_output(run, "container", "true"),
        lambda run: docker_compose_output(run, "ps"),
    ],
)
def test_output_helpers_surface_missing_cli(call: Callable[[MagicMock], str]) -> None:
    with pytest.raises(DockerUnavailableError, match="Docker CLI not found on PATH"):
        call(_raising(FileNotFoundError("docker")))


class _NoText(Exception):
    def __str__(self) -> str:
        return ""


class _ReprOnly(Exception):
    """Like pika's connector errors: no text, the cause only in the repr."""

    def __str__(self) -> str:
        return ""

    def __repr__(self) -> str:
        return "_ReprOnly: ConnectionRefusedError(111, 'Connection refused')"


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (RuntimeError("nope"), "RuntimeError: nope"),
        (RuntimeError(), "RuntimeError"),
        (_NoText(), "_NoText"),
        (_NoText("kept in args"), "_NoText: kept in args"),
        (_NoText(_ReprOnly()), "_NoText: _ReprOnly: ConnectionRefusedError(111, 'Connection refused')"),
    ],
)
def test_describe_error_is_never_empty(error: BaseException, expected: str) -> None:
    assert describe_error(error) == expected


def test_describe_error_redacts_and_clips() -> None:
    assert describe_error(RuntimeError("user:FAKE-secret@host"), redact=["FAKE-secret", ""]) == "RuntimeError: user:***@host"
    long = describe_error(RuntimeError("x" * 1000))
    assert len(long) == 300
    assert long.endswith("...")


@pytest.mark.parametrize(
    ("stderr", "expected"),
    [
        ("Error response from daemon: No such container: groovemap-neo4j\n", "Error response from daemon: No such container: groovemap-neo4j"),
        (b"no configuration file provided: not found\n", "no configuration file provided: not found"),
        ("\n  first real line  \nsecond\n", "first real line"),
        (
            'WARN[0000] The "TAG" variable is not set. Defaulting to a blank string.\nservice "neo4j" is not running\n',
            'service "neo4j" is not running',
        ),
        ('time="2026-12-14T00:00:00Z" level=warning msg="obsolete version"\n', 'time="2026-12-14T00:00:00Z" level=warning msg="obsolete version"'),
        ("", "exit status 3"),
        (None, "exit status 3"),
    ],
)
def test_command_failure_reports_the_first_stderr_line(stderr: str | bytes | None, expected: str) -> None:
    assert command_failure(subprocess.CalledProcessError(3, ["docker"], stderr=stderr)) == expected


def test_command_failure_reports_a_timeout() -> None:
    assert command_failure(subprocess.TimeoutExpired(["docker"], 60)) == "timed out after 60 seconds"
    assert command_failure(subprocess.TimeoutExpired(["docker"], 2.5)) == "timed out after 2.5 seconds"


def test_command_failure_redacts() -> None:
    error = subprocess.CalledProcessError(1, ["docker"], stderr="bad password FAKE-secret\n")
    assert command_failure(error, redact=["FAKE-secret"]) == "bad password ***"
