"""Tests for groovemap_operations/check_errors.py — the service-log error scanner.

Also pins two repository contracts:
- ``subprocess.run`` is always called with ``timeout=`` and ``TimeoutExpired``
  is caught.
- The scanned service list uses the split extractor service names
  (``extractor-discogs`` / ``extractor-musicbrainz``), never a bare
  ``extractor``.
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING
from unittest.mock import MagicMock, patch

import pytest

from groovemap_operations import check_errors
from groovemap_operations._deployment import DEFAULT_SERVICES
from groovemap_operations._transport import ObservationError


if TYPE_CHECKING:
    from collections.abc import Iterator


def _completed(stdout: str) -> MagicMock:
    result = MagicMock()
    result.stdout = stdout
    return result


def test_check_service_errors_matches_patterns() -> None:
    logs = "\n".join(
        [
            "2026-01-01 graphinator ERROR Failed to process message 'id'",
            "2026-01-01 graphinator INFO everything fine",
            "2026-01-01 graphinator Traceback (most recent call last):",
        ]
    )
    with patch.object(check_errors.subprocess, "run", return_value=_completed(logs)) as run:
        errors = check_errors.check_service_errors("graphinator", 30)

    assert any("Failed to process message" in e for e in errors)
    assert any("Traceback" in e for e in errors)
    assert "everything fine" not in " ".join(errors)
    # Contract: timeout is always supplied and the window is passed through.
    kwargs = run.call_args.kwargs
    assert kwargs["timeout"] == 60
    assert "--since=30m" in run.call_args.args[0]


def test_check_service_errors_no_matches() -> None:
    with patch.object(check_errors.subprocess, "run", return_value=_completed("INFO all good\nDEBUG noop")):
        assert check_errors.check_service_errors("graphinator") == []


def test_check_service_errors_raises_dockers_stderr_instead_of_counting_it() -> None:
    stderr = "no configuration file provided: not found\n"
    exc = subprocess.CalledProcessError(1, ["docker"], stderr=stderr)
    with patch.object(check_errors.subprocess, "run", side_effect=exc), pytest.raises(ObservationError) as raised:
        check_errors.check_service_errors("graphinator")
    assert str(raised.value) == "no configuration file provided: not found"


def test_check_service_errors_handles_timeout() -> None:
    exc = subprocess.TimeoutExpired(["docker"], 60)
    with patch.object(check_errors.subprocess, "run", side_effect=exc), pytest.raises(ObservationError, match="timed out after 60 seconds"):
        check_errors.check_service_errors("graphinator")


def test_main_reports_unreadable_logs_without_counting_them_and_exits_one(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """No Compose project: every read fails. That is not "0 errors", and it is not 6 errors."""
    monkeypatch.setattr(check_errors.sys, "argv", ["check_errors.py"])
    exc = subprocess.CalledProcessError(1, ["docker"], stderr="no configuration file provided: not found\n")
    with patch.object(check_errors.subprocess, "run", side_effect=exc), pytest.raises(SystemExit) as exit_info:
        check_errors.main()

    assert exit_info.value.code == 1
    captured = capsys.readouterr()
    assert captured.out.count("✗ Could not read logs: no configuration file provided: not found") == 6
    assert "Total errors found: 0 (6 of 6 services not confirmed: no container, not running or logs unreadable)" in captured.out
    assert "No errors found" not in captured.out
    assert "💡 Tip:" not in captured.out
    assert captured.err == f"Error: could not confirm 6 of 6 services (no container, not running or logs unreadable): {', '.join(DEFAULT_SERVICES)}\n"


def test_main_still_reports_the_readable_services_when_one_fails(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(check_errors.sys, "argv", ["check_errors.py"])

    def fake(service: str, _window: int) -> list[str]:
        if service == "tableinator":
            raise ObservationError('service "tableinator" is not running')
        return ["ERROR boom"] if service == "graphinator" else []

    with patch.object(check_errors, "check_service_errors", side_effect=fake), pytest.raises(SystemExit) as exit_info:
        check_errors.main()

    assert exit_info.value.code == 1
    captured = capsys.readouterr()
    assert "Total errors found: 1 (1 of 6 services not confirmed: no container, not running or logs unreadable)" in captured.out
    assert 'Could not read logs: service "tableinator" is not running' in captured.out
    assert captured.err == "Error: could not confirm 1 of 6 services (no container, not running or logs unreadable): tableinator\n"


@pytest.mark.usefixtures("tty")
def test_main_reports_grouped_errors(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(check_errors.sys, "argv", ["check_errors.py", "15"])

    def fake(service: str, _window: int) -> list[str]:
        if service == "graphinator":
            return [
                "ERROR Failed to process message 'id'",
                "ERROR Failed to process message 'id'",
                "2026 - svc - ERROR - some other failure",
                "ERROR bare error line without a hyphen group",
                "a plain line without markers",
            ]
        return []

    with patch.object(check_errors, "check_service_errors", side_effect=fake):
        check_errors.main()

    out = capsys.readouterr().out
    assert "last 15 minutes" in out
    assert "Failed to process message: 'id' (x2)" in out
    assert "No errors found" in out  # services with no errors
    assert "Total errors found:" in out
    assert "💡 Tip:" in out


def test_main_default_window_and_no_errors(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(check_errors.sys, "argv", ["check_errors.py"])
    with patch.object(check_errors, "check_service_errors", return_value=[]):
        check_errors.main()
    out = capsys.readouterr().out
    assert "last 60 minutes" in out
    assert "Total errors found: 0" in out
    assert "💡 Tip:" not in out  # no tip when nothing to show


def test_main_scans_split_extractor_services(monkeypatch: pytest.MonkeyPatch) -> None:
    """Repository contract: no bare 'extractor' service; both split names present."""
    monkeypatch.setattr(check_errors.sys, "argv", ["check_errors.py"])
    seen: list[str] = []

    def record(service: str, _window: int) -> list[str]:
        seen.append(service)
        return []

    with patch.object(check_errors, "check_service_errors", side_effect=record):
        check_errors.main()

    assert "extractor-discogs" in seen
    assert "extractor-musicbrainz" in seen
    assert "extractor" not in seen


def test_main_exits_with_one_line_error_when_docker_missing(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(check_errors.sys, "argv", ["check_errors.py"])
    monkeypatch.setenv("PATH", "")  # no docker binary can be found
    with pytest.raises(SystemExit) as exit_info:
        check_errors.main()
    assert exit_info.value.code == 1
    captured = capsys.readouterr()
    assert captured.err == "Error: Docker CLI not found on PATH\n"
    assert "Traceback" not in captured.err


def test_check_service_errors_ignores_info_lines_mentioning_errors() -> None:
    logs = "graphinator-1  | 2026-12-14 10:00:00,123 - graphinator - INFO - Batch complete: 500 processed, 0 errors"
    with patch.object(check_errors.subprocess, "run", return_value=_completed(logs)):
        assert check_errors.check_service_errors("graphinator") == []


def test_check_service_errors_strips_compose_prefix_and_timestamp_so_repeats_group(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(check_errors.sys, "argv", ["check_errors.py"])
    logs = "\n".join(
        [
            "graphinator-1  | 2026-12-14 10:00:00,123 - graphinator - ERROR - Neo4j timeout",
            "graphinator-1  | 2026-12-14 10:00:05,456 - graphinator - ERROR - Neo4j timeout",
        ]
    )
    with patch.object(check_errors.subprocess, "run", return_value=_completed(logs)):
        assert check_errors.check_service_errors("graphinator") == ["graphinator - ERROR - Neo4j timeout"] * 2
        check_errors.main()
    out = capsys.readouterr().out
    assert "• Neo4j timeout (x2)" in out


def test_check_service_errors_masks_credentials_in_log_lines() -> None:
    logs = (
        "svc | 2026-12-14 10:00:00 - ERROR - Cannot reach bolt://neo4j:FAKE-log-pw@db:7687\n"
        "svc | ERROR retry with password=FAKE-kv-pw token=FAKE-tok\n"
    )
    with patch("groovemap_operations.check_errors.docker_compose_output", return_value=logs):
        errors = check_errors.check_service_errors("graphinator")
    joined = "\n".join(errors)
    assert "FAKE-log-pw" not in joined
    assert "FAKE-kv-pw" not in joined
    assert "FAKE-tok" not in joined
    assert "bolt://neo4j:***@db:7687" in joined


@pytest.mark.usefixtures("tty")
def test_main_scans_the_services_named_in_groovemap_services(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The evidence: the six service names were a literal list, so a renamed deployment could not be scanned."""
    monkeypatch.setattr(check_errors.sys, "argv", ["check_errors.py", "30"])
    monkeypatch.setenv("GROOVEMAP_SERVICES", "ingest-discogs,graph-writer")
    logs = "graph-writer-1  | 2026-12-14 10:00:00,123 - graph-writer - ERROR - Neo4j timeout"
    with patch.object(check_errors.subprocess, "run", return_value=_completed(logs)) as run:
        check_errors.main()

    assert [call.args[0] for call in run.call_args_list] == [
        ["docker", "compose", "logs", "ingest-discogs", "--since=30m"],
        ["docker", "compose", "logs", "graph-writer", "--since=30m"],
    ]
    out = capsys.readouterr().out
    assert "📋 INGEST-DISCOGS" in out
    assert "📋 GRAPH-WRITER" in out
    assert "GRAPHINATOR" not in out
    assert "Total errors found: 2" in out


def test_main_counts_unreadable_services_out_of_the_configured_list(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(check_errors.sys, "argv", ["check_errors.py"])
    monkeypatch.setenv("GROOVEMAP_SERVICES", "ingest-discogs graph-writer")
    exc = subprocess.CalledProcessError(1, ["docker"], stderr="no such service: ingest-discogs\n")
    with patch.object(check_errors.subprocess, "run", side_effect=exc), pytest.raises(SystemExit) as exit_info:
        check_errors.main()

    assert exit_info.value.code == 1
    captured = capsys.readouterr()
    assert "Total errors found: 0 (2 of 2 services not confirmed: no container, not running or logs unreadable)" in captured.out
    assert captured.err == "Error: could not confirm 2 of 2 services (no container, not running or logs unreadable): ingest-discogs, graph-writer\n"


def test_main_refuses_an_invalid_service_list_before_running_docker(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(check_errors.sys, "argv", ["check_errors.py"])
    monkeypatch.setenv("GROOVEMAP_SERVICES", "graphinator,--since=999m")
    with patch.object(check_errors.subprocess, "run") as run, pytest.raises(SystemExit) as exit_info:
        check_errors.main()

    assert exit_info.value.code == 2
    run.assert_not_called()
    captured = capsys.readouterr()
    assert (
        captured.err
        == "Error: GROOVEMAP_SERVICES has an invalid Docker name: it must start with a letter or digit and hold only letters, digits, '_', '.' and '-'\n"
    )
    assert "Checking for errors" not in captured.out


class _EveryServiceRuns(dict):
    """A Compose project in which every service has a running container."""

    def get(self, key, default=None):  # type: ignore[override]  # noqa: ARG002
        return "running"

    def __contains__(self, key: object) -> bool:
        return True


@pytest.fixture(autouse=True)
def _compose_reports_running_containers() -> Iterator[None]:
    """These tests are about the log scan; the container-state tests live in test_unobserved_and_interrupts."""
    with (
        patch.object(check_errors._services, "compose_service_states", return_value=_EveryServiceRuns()),
        patch.object(check_errors._services, "enabled_services", return_value=None),
    ):
        yield
