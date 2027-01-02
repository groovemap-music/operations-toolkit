"""F5 (no container), F6 (200 that is not metrics) and F15 (Ctrl+C) across the commands."""

from __future__ import annotations

import json
import subprocess
from unittest.mock import MagicMock, patch

import pytest
import requests

from groovemap_operations import check_errors, check_queues, debug_message, healthcheck, monitor_queues, queue_metrics, system_monitor
from groovemap_operations._transport import ObservationError


def _ps(*rows: dict) -> str:
    return "\n".join(json.dumps(r) for r in rows)


def _run_factory(ps_output: str, logs: dict[str, str] | None = None, ps_error: Exception | None = None):
    logs = logs or {}

    def run(argv, **_kwargs):
        if "ps" in argv:
            if ps_error:
                raise ps_error
            return MagicMock(stdout=ps_output)
        service = argv[argv.index("logs") + 1]
        value = logs[service]
        if isinstance(value, Exception):
            raise value
        return MagicMock(stdout=value)

    return run


def test_service_without_container_is_not_reported_as_no_errors(capsys, monkeypatch) -> None:
    monkeypatch.setenv("GROOVEMAP_SERVICES", "graphinator tableinator")
    ps = _ps({"Service": "graphinator", "State": "running"})
    with patch.object(check_errors.subprocess, "run", side_effect=_run_factory(ps, {"graphinator": "INFO ok"})):
        unreadable = check_errors._run(["graphinator", "tableinator"], 5)
    out = capsys.readouterr().out
    assert "No errors found" in out  # the healthy, running service still says so
    assert "TABLEINATOR\n----------------------------------------\n  ✗ no container" in out
    assert out.count("No errors found") == 1
    assert unreadable == ["tableinator"]


def test_stopped_container_is_reported_as_stopped(capsys) -> None:
    ps = _ps({"Service": "graphinator", "State": "exited", "ExitCode": 3})
    with patch.object(check_errors.subprocess, "run", side_effect=_run_factory(ps, {"graphinator": "INFO ok"})):
        unreadable = check_errors._run(["graphinator"], 5)
    out = capsys.readouterr().out
    assert "not running (exited)" in out
    assert "No errors found" not in out
    assert unreadable == ["graphinator"]


def test_running_container_with_unreadable_logs_is_its_own_answer(capsys) -> None:
    ps = _ps({"Service": "graphinator", "State": "running"})
    denied = subprocess.CalledProcessError(1, ["docker"], stderr="permission denied while trying to connect\n")
    with patch.object(check_errors.subprocess, "run", side_effect=_run_factory(ps, {"graphinator": denied})):
        unreadable = check_errors._run(["graphinator"], 5)
    out = capsys.readouterr().out
    assert "Could not read logs: permission denied" in out
    assert "No errors found" not in out
    assert unreadable == ["graphinator"]


def test_docker_not_answering_is_not_no_errors(capsys) -> None:
    down = subprocess.CalledProcessError(1, ["docker"], stderr="Cannot connect to the Docker daemon\n")
    with patch.object(check_errors.subprocess, "run", side_effect=_run_factory("", ps_error=down)):
        unreadable = check_errors._run(["graphinator", "tableinator"], 5)
    out = capsys.readouterr().out
    assert "Cannot connect to the Docker daemon" in out
    assert "No errors found" not in out
    assert unreadable == ["graphinator", "tableinator"]


def test_system_monitor_service_without_container_is_not_no_recent_errors(capsys, monkeypatch) -> None:
    monkeypatch.setenv("GROOVEMAP_SERVICES", "graphinator")
    with (
        patch.object(system_monitor, "get_docker_stats", return_value=[]),
        patch.object(system_monitor, "get_queue_stats", return_value=[]),
        patch.object(system_monitor, "check_neo4j_status", return_value="ok"),
        patch.object(system_monitor, "check_postgres_status", return_value="ok"),
        patch.object(system_monitor, "get_service_logs", return_value="INFO ok"),
    ):
        rc = system_monitor.monitor_system()
    captured = capsys.readouterr()
    assert "No recent errors found" not in captured.out
    assert "graphinator: no container" in captured.out
    assert rc == 1


@pytest.mark.parametrize("body", ["<html><body>Sign in</body></html>", "", '{"error": "not found"}'])
def test_a_200_that_is_not_metrics_is_a_failed_read(body: str) -> None:
    response = MagicMock(text=body)
    response.raise_for_status.return_value = None
    with pytest.raises(queue_metrics.NotMetricsError):
        queue_metrics.fetch_queue_metrics("http://broker:15692", request_get=MagicMock(return_value=response))


def test_an_empty_broker_is_still_a_valid_empty_answer() -> None:
    body = "# TYPE rabbitmq_detailed_queue_messages_ready gauge\n# HELP rabbitmq_detailed_queue_messages_ready Messages ready\n"
    response = MagicMock(text=body)
    response.raise_for_status.return_value = None
    assert queue_metrics.fetch_queue_metrics("http://broker:15692", request_get=MagicMock(return_value=response)) == []


def test_check_queues_exits_one_for_a_200_that_is_not_metrics(capsys) -> None:
    with patch.object(check_queues.queue_metrics, "fetch_queue_metrics", side_effect=queue_metrics.NotMetricsError()):
        assert check_queues.check_rabbitmq_queues(1) == 1
    captured = capsys.readouterr()
    assert "not Prometheus metrics" in captured.err
    assert "No consumer queues found" not in captured.out


def test_system_monitor_reports_a_200_that_is_not_metrics_as_unobserved() -> None:
    with (
        patch.object(system_monitor.queue_metrics, "fetch_queue_metrics", side_effect=queue_metrics.NotMetricsError()),
        pytest.raises(ObservationError, match="not Prometheus metrics"),
    ):
        system_monitor.get_queue_stats("http://broker:15692")


@pytest.mark.parametrize(
    ("module", "name", "argv"),
    [
        (check_queues, "check_rabbitmq_queues", ["groovemap-check-queues"]),
        (check_errors, "_run", ["groovemap-check-errors"]),
        (system_monitor, "monitor_system", ["groovemap-system-monitor"]),
        (healthcheck, "check_process", ["groovemap-healthcheck", "python"]),
        (debug_message, "get_message_from_queue", ["groovemap-debug-message", "artists"]),
    ],
)
def test_ctrl_c_ends_quietly_with_130(module, name: str, argv: list[str], monkeypatch, capsys) -> None:
    monkeypatch.setattr("sys.argv", argv)
    with patch.object(module, name, side_effect=KeyboardInterrupt), pytest.raises(SystemExit) as exit_info:
        module.main()
    assert exit_info.value.code == 130
    assert "Traceback" not in capsys.readouterr().err


def test_monitor_queues_keeps_its_clean_stop() -> None:
    with patch.object(monitor_queues, "get_queue_stats", side_effect=KeyboardInterrupt):
        monitor_queues.monitor_queues(1)  # returns, exit 0: stopping is how this command ends


def test_request_exception_base_is_kept() -> None:
    assert issubclass(queue_metrics.NotMetricsError, requests.RequestException)


def test_system_monitor_still_says_a_running_clean_service_has_no_errors(capsys, monkeypatch) -> None:
    monkeypatch.setenv("GROOVEMAP_SERVICES", "graphinator tableinator")
    containers = [{"Service": "graphinator", "State": "running"}]
    with (
        patch.object(system_monitor, "get_docker_stats", return_value=containers),
        patch.object(system_monitor, "get_queue_stats", return_value=[]),
        patch.object(system_monitor, "check_neo4j_status", return_value="ok"),
        patch.object(system_monitor, "check_postgres_status", return_value="ok"),
        patch.object(system_monitor, "get_service_logs", return_value="INFO ok"),
    ):
        system_monitor.monitor_system()
    out = capsys.readouterr().out
    assert "Clean (no errors in the last 50 lines): graphinator" in out
    assert "tableinator: no container" in out


def test_compose_ps_parsing_and_states() -> None:
    from groovemap_operations import _services

    rows = _services.parse_compose_ps('[{"Service": "a", "State": "exited"}, {"Service": "a", "State": "running"}, {"Name": "x"}, {"Service": "b"}]')
    assert _services.service_states(rows) == {"a": "running", "b": "unknown"}
    assert _services.parse_compose_ps("") == []
    with pytest.raises(ObservationError, match="unreadable docker compose ps output"):
        _services.parse_compose_ps("not json")
    assert _services.describe_state("running") is None
    assert _services.describe_state(None) == "no container"
    assert _services.describe_state("exited") == "not running (exited)"


def test_compose_ps_timeout_is_an_observation_error() -> None:
    from groovemap_operations import _services

    with (
        patch.object(_services.subprocess, "run", side_effect=subprocess.TimeoutExpired(["docker"], 60)),
        pytest.raises(ObservationError, match="timed out"),
    ):
        _services.compose_service_states()


def _with_config(ps: str, enabled: str | Exception, logs: dict[str, str]):
    base = _run_factory(ps, logs)

    def run(argv, **kwargs):
        if "config" in argv:
            if isinstance(enabled, Exception):
                raise enabled
            return MagicMock(stdout=enabled)
        return base(argv, **kwargs)

    return run


_DEFAULTS = ["extractor-discogs", "extractor-musicbrainz"]
_DISCOGS_ONLY_PS = _ps({"Service": "extractor-discogs", "State": "running"})


def test_default_service_behind_a_profile_that_is_off_is_not_a_failure(capsys, monkeypatch) -> None:
    monkeypatch.delenv("GROOVEMAP_SERVICES", raising=False)
    run = _with_config(_DISCOGS_ONLY_PS, "extractor-discogs\n", {"extractor-discogs": "INFO ok"})
    with patch.object(check_errors.subprocess, "run", side_effect=run):
        unreadable = check_errors._run(_DEFAULTS, 5)
    out = capsys.readouterr().out
    assert unreadable == []
    assert "not enabled in this Compose project" in out
    assert out.count("No errors found") == 1


def test_enabled_service_without_a_container_is_still_a_failure(capsys, monkeypatch) -> None:
    monkeypatch.delenv("GROOVEMAP_SERVICES", raising=False)
    run = _with_config(_DISCOGS_ONLY_PS, "extractor-discogs\nextractor-musicbrainz\n", {"extractor-discogs": "INFO ok"})
    with patch.object(check_errors.subprocess, "run", side_effect=run):
        assert check_errors._run(_DEFAULTS, 5) == ["extractor-musicbrainz"]
    assert "✗ no container" in capsys.readouterr().out


def test_a_service_named_in_groovemap_services_is_always_strict(monkeypatch) -> None:
    monkeypatch.setenv("GROOVEMAP_SERVICES", "extractor-discogs extractor-musicbrainz")
    run = _with_config(_DISCOGS_ONLY_PS, "extractor-discogs\n", {"extractor-discogs": "INFO ok"})
    with patch.object(check_errors.subprocess, "run", side_effect=run):
        assert check_errors._run(_DEFAULTS, 5) == ["extractor-musicbrainz"]


@pytest.mark.parametrize("enabled", ["", "some-other-service\n", subprocess.CalledProcessError(1, ["docker"], stderr="WARN value=secret\n")])
def test_no_enabled_default_or_unreadable_config_stays_strict(enabled, monkeypatch) -> None:
    monkeypatch.delenv("GROOVEMAP_SERVICES", raising=False)
    run = _with_config("", enabled, {})
    with patch.object(check_errors.subprocess, "run", side_effect=run):
        assert check_errors._run(_DEFAULTS, 5) == _DEFAULTS


def test_system_monitor_does_not_fail_a_default_service_behind_an_off_profile(capsys, monkeypatch) -> None:
    monkeypatch.delenv("GROOVEMAP_SERVICES", raising=False)
    monkeypatch.setattr(system_monitor, "log_services", lambda: _DEFAULTS)
    containers = [{"Service": "extractor-discogs", "State": "running"}]
    with (
        patch.object(system_monitor, "get_docker_stats", return_value=containers),
        patch.object(system_monitor, "get_queue_stats", return_value=[]),
        patch.object(system_monitor, "check_neo4j_status", return_value="ok"),
        patch.object(system_monitor, "check_postgres_status", return_value="ok"),
        patch.object(system_monitor, "get_service_logs", return_value="INFO ok"),
        patch.object(system_monitor.subprocess, "run", side_effect=_with_config("", "extractor-discogs\n", {})),
    ):
        rc = system_monitor.monitor_system()
    out = capsys.readouterr().out
    assert rc == 0
    assert "extractor-musicbrainz: not enabled in this Compose project" in out
    assert "No recent errors found in service logs" in out  # every enabled service was read and is clean
