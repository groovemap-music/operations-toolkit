"""F9 and F16: a bad setting exits 2 in every command, copy says what it means, and no password reaches a command line."""

from __future__ import annotations

import subprocess
import sys
from unittest.mock import MagicMock, patch

import pytest

from groovemap_operations import check_errors, check_queues, debug_message, system_monitor


def _exit_code(module: object, name: str, monkeypatch: pytest.MonkeyPatch) -> int:
    monkeypatch.setattr(sys, "argv", [name])
    with pytest.raises(SystemExit) as done:
        module.main()  # type: ignore[attr-defined]
    return int(done.value.code)  # type: ignore[arg-type]


def test_a_bad_container_setting_is_a_usage_error_for_check_queues(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("RABBITMQ_CONTAINER", "--privileged")
    with patch.object(check_queues.queue_metrics, "fetch_queue_metrics") as fetch:
        assert _exit_code(check_queues, "groovemap-check-queues", monkeypatch) == 2
    fetch.assert_not_called()
    err = capsys.readouterr().err
    assert err.startswith("Error: RABBITMQ_CONTAINER has an invalid Docker name")
    assert "--privileged" not in err


@pytest.mark.parametrize("variable", ["NEO4J_CONTAINER", "POSTGRES_CONTAINER", "GROOVEMAP_SERVICES"])
def test_a_bad_setting_is_a_usage_error_for_system_monitor(
    variable: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(variable, "--privileged")
    with patch.object(system_monitor, "monitor_system") as monitor:
        assert _exit_code(system_monitor, "groovemap-system-monitor", monkeypatch) == 2
    monitor.assert_not_called()
    assert capsys.readouterr().err.startswith(f"Error: {variable} has an invalid Docker name")


def test_a_bad_setting_is_a_usage_error_for_check_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GROOVEMAP_SERVICES", "-x")
    assert _exit_code(check_errors, "groovemap-check-errors", monkeypatch) == 2


def test_a_refused_clear_login_is_a_usage_error_for_the_peek(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("RABBITMQ_HOST", "rabbitmq.example.test")
    monkeypatch.setenv("RABBITMQ_TLS", "false")
    monkeypatch.setenv("RABBITMQ_PASSWORD", "FAKE-pw-not-real")
    monkeypatch.setattr(sys, "argv", ["groovemap-debug-message", "releases"])
    with patch.object(debug_message.pika, "BlockingConnection") as connect, pytest.raises(SystemExit) as done:
        debug_message.main()
    assert done.value.code == 2
    connect.assert_not_called()
    assert "FAKE-pw-not-real" not in capsys.readouterr().err


def test_the_peek_passes_no_password_to_any_process(monkeypatch: pytest.MonkeyPatch) -> None:
    """The peek logs in from this process with pika: no subprocess exists, so no `ps` line can hold the password."""
    monkeypatch.setenv("RABBITMQ_PASSWORD", "FAKE-pw-not-real")
    connection = MagicMock()
    connection.channel.return_value.basic_get.return_value = (None, None, None)
    with patch.object(debug_message.pika, "BlockingConnection", return_value=connection), patch.object(subprocess, "Popen") as spawn:
        assert debug_message.get_message_from_queue("q", username="fake-user") is None
    spawn.assert_not_called()


def test_neo4j_password_travels_in_the_environment_never_on_the_command_line(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEO4J_PASSWORD", "FAKE-pw-not-real")
    monkeypatch.delenv("NEO4J_PASSWORD_FILE", raising=False)
    completed = MagicMock(stdout="label, count\n")
    with patch.object(system_monitor.subprocess, "run", return_value=completed) as run:
        system_monitor.check_neo4j_status()
    for call in run.call_args_list:
        assert "FAKE-pw-not-real" not in " ".join(call.args[0])


def test_an_empty_sha256_prints_no_ellipsis(capsys: pytest.CaptureFixture[str]) -> None:
    debug_message.analyze_message({"id": "1", "sha256": "", "title": "t"}, "releases", "discogs")
    out = capsys.readouterr().out
    assert "SHA256: \n" in out
    assert "SHA256: ..." not in out


def test_an_ellipsis_marks_only_text_that_was_cut(capsys: pytest.CaptureFixture[str]) -> None:
    debug_message.analyze_message({"id": "short", "sha256": "a" * 64, "title": "x" * 80}, "releases", "discogs")
    out = capsys.readouterr().out
    assert "✓ id: short\n" in out
    assert f"SHA256: {'a' * 16}...\n" in out
    assert f"✓ title: {'x' * 50}...\n" in out


def _monitor_with_logs(logs: str, capsys: pytest.CaptureFixture[str]) -> str:
    with (
        patch.object(system_monitor, "get_docker_stats", return_value=[{"Service": "graphinator", "State": "running"}]),
        patch.object(system_monitor, "get_queue_stats", return_value=[]),
        patch.object(system_monitor, "check_neo4j_status", return_value="neo4j ok"),
        patch.object(system_monitor, "check_postgres_status", return_value="pg ok"),
        patch.object(system_monitor, "get_service_logs", return_value=logs),
        patch.dict("os.environ", {"GROOVEMAP_SERVICES": "graphinator"}),
    ):
        system_monitor.monitor_system()
    return capsys.readouterr().out


def test_system_monitor_adds_an_ellipsis_only_to_a_cut_log_line(capsys: pytest.CaptureFixture[str]) -> None:
    out = _monitor_with_logs("x - ERROR - short line", capsys)
    assert "    x - ERROR - short line\n" in out
    out = _monitor_with_logs("x - ERROR - " + "y" * 200, capsys)
    assert "y" * 88 + "...\n" in out


def test_system_monitor_help_describes_what_it_reports(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["groovemap-system-monitor", "--help"])
    with pytest.raises(SystemExit):
        system_monitor.main()
    out = " ".join(capsys.readouterr().out.split())
    assert "host" not in out.lower()  # it reads no host data
    assert "database" in out


def test_the_gitleaks_config_keeps_the_default_rules_on() -> None:
    """An empty .gitleaks.toml loads zero rules, so `just secret-scan` finds nothing at all."""
    import tomllib
    from pathlib import Path

    config = tomllib.loads((Path(__file__).resolve().parents[1] / ".gitleaks.toml").read_text())
    assert config["extend"]["useDefault"] is True
