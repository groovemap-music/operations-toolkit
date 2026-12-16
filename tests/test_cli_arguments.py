"""Every installed command answers `--help` and `--version` under its own name and rejects bad arguments."""

from __future__ import annotations

import importlib
from unittest.mock import patch

import pytest

from utilities import _cli


COMMANDS = {
    "groovemap-check-errors": "utilities.check_errors",
    "groovemap-check-queues": "utilities.check_queues",
    "groovemap-debug-message": "utilities.debug_message",
    "groovemap-healthcheck": "utilities.healthcheck",
    "groovemap-monitor-queues": "utilities.monitor_queues",
    "groovemap-system-monitor": "utilities.system_monitor",
}


@pytest.mark.parametrize(("command", "module"), COMMANDS.items())
def test_help_prints_usage_under_the_command_name_and_runs_nothing(
    command: str, module: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    mod = importlib.import_module(module)
    monkeypatch.setattr("sys.argv", [command, "--help"])
    with (
        patch("subprocess.run", side_effect=AssertionError("--help must not run anything")),
        patch("requests.get", side_effect=AssertionError("--help must not touch the network")),
        pytest.raises(SystemExit) as exc,
    ):
        mod.main()
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert f"usage: {command}" in out
    assert ".py" not in out.split("\n", 1)[0]


@pytest.mark.parametrize(("command", "module"), COMMANDS.items())
def test_version_prints_the_command_name_and_package_version(
    command: str, module: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.argv", [command, "--version"])
    with pytest.raises(SystemExit) as exc:
        importlib.import_module(module).main()
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"{command} {_cli.package_version()}"


@pytest.mark.parametrize(
    ("command", "module", "args"),
    [
        ("groovemap-check-errors", "utilities.check_errors", ["--help-me"]),
        ("groovemap-check-errors", "utilities.check_errors", ["abc"]),
        ("groovemap-check-errors", "utilities.check_errors", ["0"]),
        ("groovemap-monitor-queues", "utilities.monitor_queues", ["abc"]),
        ("groovemap-monitor-queues", "utilities.monitor_queues", ["-3"]),
        ("groovemap-check-queues", "utilities.check_queues", ["extra"]),
        ("groovemap-system-monitor", "utilities.system_monitor", ["extra"]),
        ("groovemap-healthcheck", "utilities.healthcheck", []),
        ("groovemap-healthcheck", "utilities.healthcheck", ["a", "b"]),
        ("groovemap-debug-message", "utilities.debug_message", ["--bogus"]),
    ],
)
def test_bad_arguments_are_a_usage_error_not_a_traceback_or_a_run(
    command: str, module: str, args: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.argv", [command, *args])
    with (
        patch("subprocess.run", side_effect=AssertionError("bad arguments must not run anything")),
        patch("requests.get", side_effect=AssertionError("bad arguments must not touch the network")),
        pytest.raises(SystemExit) as exc,
    ):
        importlib.import_module(module).main()
    assert exc.value.code == 2
    assert f"usage: {command}" in capsys.readouterr().err


def test_version_is_unknown_when_the_package_is_not_installed() -> None:
    from importlib.metadata import PackageNotFoundError

    with patch.object(_cli, "version", side_effect=PackageNotFoundError):
        assert _cli.package_version() == "unknown"
