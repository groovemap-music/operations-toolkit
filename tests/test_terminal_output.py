"""Output rough edges: no emoji or control codes when piped, labelled PostgreSQL columns, accurate recipe text."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from unittest.mock import MagicMock, patch

import pytest

from groovemap_operations import _terminal, check_errors, check_queues, debug_message, monitor_queues, system_monitor


ANSI = re.compile(r"\x1b\[")
# Emoji and pictographs, plus the variation selector that follows a few of them.
EMOJI = re.compile("[\U0001f300-\U0001faff\u2600-\u27bf\ufe0f]")


def _clean(text: str) -> None:
    assert not ANSI.search(text)
    assert not EMOJI.search(text.replace("✓", "").replace("✗", ""))


def _system_monitor_output() -> None:
    with (
        patch.object(system_monitor, "get_docker_stats", return_value=[{"Name": "a", "State": "running"}]),
        patch.object(system_monitor, "get_queue_stats", return_value=[]),
        patch.object(system_monitor, "check_neo4j_status", return_value="label, count\n"),
        patch.object(system_monitor, "check_postgres_status", return_value="relname | size | rows\n"),
        patch.object(system_monitor, "log_services", return_value=[]),
    ):
        system_monitor.monitor_system()


def _monitor_queues_output() -> None:
    queue = {"name": "q", "vhost": "/", "messages_ready": 1, "messages_unacknowledged": 2, "messages": 3}
    with (
        patch.object(monitor_queues, "get_queue_stats", return_value=[queue]),
        patch.object(monitor_queues.time, "sleep", side_effect=KeyboardInterrupt),
    ):
        monitor_queues.monitor_queues(interval=1)


def _check_errors_output() -> None:
    with patch.object(check_errors, "check_service_errors", return_value=["x ERROR boom"]):
        check_errors._run(["a"], 5)
    with patch.object(check_errors, "check_service_errors", return_value=[]):
        check_errors._run(["b"], 5)


@pytest.mark.parametrize("scenario", [_system_monitor_output, _monitor_queues_output, _check_errors_output])
def test_piped_output_has_no_ansi_and_no_emoji(scenario, capsys) -> None:
    scenario()
    out = capsys.readouterr().out
    assert out.strip()
    _clean(out)


def test_piped_output_keeps_the_plain_text(capsys) -> None:
    _system_monitor_output()
    out = capsys.readouterr().out
    assert "Docker Container Status:" in out
    assert "PostgreSQL Database Status:" in out
    assert "Recent Errors (last 50 lines):" in out


@pytest.mark.usefixtures("tty")
def test_no_color_disables_decoration_on_a_terminal(monkeypatch, capsys) -> None:
    monkeypatch.setenv("NO_COLOR", "1")
    _system_monitor_output()
    _clean(capsys.readouterr().out)


@pytest.mark.usefixtures("tty")
def test_terminal_path_keeps_emoji_and_screen_codes(capsys) -> None:
    _system_monitor_output()
    out = capsys.readouterr().out
    assert "📦 Docker Container Status:" in out
    assert "🐘 PostgreSQL Database Status:" in out
    assert "⚠️ Recent Errors" in out
    _monitor_queues_output()
    out = capsys.readouterr().out
    assert out.startswith("Monitoring")
    assert "\033[2J\033[H" in out
    assert "\033[93m" in out  # the unacked row stays highlighted


@pytest.mark.usefixtures("capsys")
def test_is_interactive_follows_isatty(monkeypatch) -> None:
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setattr(type(sys.stdout), "isatty", lambda _: False)
    assert not _terminal.is_interactive()
    monkeypatch.setattr(type(sys.stdout), "isatty", lambda _: True)
    assert _terminal.is_interactive()
    monkeypatch.setenv("NO_COLOR", "")
    assert _terminal.is_interactive()  # an empty NO_COLOR does not count
    monkeypatch.setenv("NO_COLOR", "1")
    assert not _terminal.is_interactive()


def test_debug_message_uses_the_shared_helper() -> None:
    assert debug_message.mark is _terminal.mark
    assert debug_message.mark("🔍") == ""


def test_postgres_query_prints_column_headers() -> None:
    completed = MagicMock(stdout="relname | size | rows\n")
    with patch.object(system_monitor.subprocess, "run", return_value=completed) as run:
        system_monitor.check_postgres_status()
    command = run.call_args.args[0]
    assert command[command.index("psql") :].count("-t") == 0
    assert "-c" in command


def test_unreachable_hint_uses_compose_v2(capsys) -> None:
    import requests

    with patch.object(check_queues.queue_metrics, "fetch_queue_metrics", side_effect=requests.ConnectionError):
        assert check_queues.check_rabbitmq_queues(interval=1) == 1
    err = capsys.readouterr().err
    assert "docker compose up -d" in err
    assert "docker-compose" not in err


def _just_list() -> dict[str, str]:
    result = subprocess.run([shutil.which("just") or "just", "--list", "--unsorted"], capture_output=True, text=True, check=True)  # noqa: S603
    docs: dict[str, str] = {}
    for line in result.stdout.splitlines()[1:]:
        name, _, doc = line.strip().partition("#")
        docs[name.strip()] = doc.strip()
    return docs


def test_just_list_describes_check_queues_as_two_samples_with_rabbitmqctl() -> None:
    doc = _just_list()["check-queues"]
    assert "two" in doc
    assert "rabbitmqctl" in doc
    assert "one" not in doc.split()


def test_just_list_shows_the_whole_bump_description_on_one_line() -> None:
    doc = _just_list()["bump"]
    assert "version" in doc
    assert "never commits, tags, pushes or publishes" in doc
