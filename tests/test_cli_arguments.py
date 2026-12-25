"""Every installed command answers `--help` and `--version` under its own name and rejects bad arguments."""

from __future__ import annotations

import importlib
from unittest.mock import patch

import pytest

from groovemap_operations import _cli


COMMANDS = {
    "groovemap-check-errors": "groovemap_operations.check_errors",
    "groovemap-check-queues": "groovemap_operations.check_queues",
    "groovemap-debug-message": "groovemap_operations.debug_message",
    "groovemap-healthcheck": "groovemap_operations.healthcheck",
    "groovemap-monitor-queues": "groovemap_operations.monitor_queues",
    "groovemap-system-monitor": "groovemap_operations.system_monitor",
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
        ("groovemap-check-errors", "groovemap_operations.check_errors", ["--help-me"]),
        ("groovemap-check-errors", "groovemap_operations.check_errors", ["abc"]),
        ("groovemap-check-errors", "groovemap_operations.check_errors", ["0"]),
        ("groovemap-monitor-queues", "groovemap_operations.monitor_queues", ["abc"]),
        ("groovemap-monitor-queues", "groovemap_operations.monitor_queues", ["-3"]),
        ("groovemap-check-queues", "groovemap_operations.check_queues", ["extra"]),
        ("groovemap-system-monitor", "groovemap_operations.system_monitor", ["extra"]),
        ("groovemap-healthcheck", "groovemap_operations.healthcheck", []),
        ("groovemap-healthcheck", "groovemap_operations.healthcheck", ["a", "b"]),
        ("groovemap-debug-message", "groovemap_operations.debug_message", ["--bogus"]),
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


@pytest.mark.parametrize(
    ("command", "module", "value", "reason"),
    [
        ("groovemap-monitor-queues", "groovemap_operations.monitor_queues", "-1", "must be at least 1, got -1"),
        ("groovemap-monitor-queues", "groovemap_operations.monitor_queues", "0", "must be at least 1, got 0"),
        ("groovemap-monitor-queues", "groovemap_operations.monitor_queues", "abc", "invalid integer: 'abc'"),
        ("groovemap-monitor-queues", "groovemap_operations.monitor_queues", "1.5", "invalid integer: '1.5'"),
        ("groovemap-monitor-queues", "groovemap_operations.monitor_queues", "86401", "must be at most 86400, got 86401"),
        # Used to reach time.sleep and end in an OverflowError traceback.
        ("groovemap-monitor-queues", "groovemap_operations.monitor_queues", "10000000000000", "must be at most 86400, got 10000000000000"),
        ("groovemap-check-errors", "groovemap_operations.check_errors", "-1", "must be at least 1, got -1"),
        ("groovemap-check-errors", "groovemap_operations.check_errors", "0", "must be at least 1, got 0"),
        ("groovemap-check-errors", "groovemap_operations.check_errors", "abc", "invalid integer: 'abc'"),
        ("groovemap-check-errors", "groovemap_operations.check_errors", "525601", "must be at most 525600, got 525601"),
    ],
)
def test_out_of_range_numbers_exit_two_with_one_error_line_and_contact_nothing(
    command: str, module: str, value: str, reason: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The F11 scenario: `groovemap-monitor-queues -1` ended in a ValueError traceback and 0 spun on the broker."""
    monkeypatch.setattr("sys.argv", [command, value])
    with (
        # Session.send is where every requests call lands, however the caller bound requests.get.
        patch("requests.sessions.Session.send", side_effect=AssertionError("a rejected argument must not touch the network")) as send,
        patch("subprocess.run", side_effect=AssertionError("a rejected argument must not run anything")) as run,
        patch("time.sleep", side_effect=AssertionError("a rejected argument must not sleep")),
        pytest.raises(SystemExit) as exc,
    ):
        importlib.import_module(module).main()
    assert exc.value.code == 2
    usage, error = capsys.readouterr().err.splitlines()[-2:]
    assert usage.startswith(f"usage: {command}")
    first_argument = "interval" if command == "groovemap-monitor-queues" else "minutes"
    assert error == f"{command}: error: argument {first_argument}: {reason}"
    send.assert_not_called()
    run.assert_not_called()


@pytest.mark.parametrize(
    ("command", "module", "runner"),
    [
        ("groovemap-monitor-queues", "groovemap_operations.monitor_queues", "monitor_queues"),
        ("groovemap-check-errors", "groovemap_operations.check_errors", "_run"),
    ],
)
def test_one_is_accepted(command: str, module: str, runner: str, monkeypatch: pytest.MonkeyPatch) -> None:
    mod = importlib.import_module(module)
    monkeypatch.setattr("sys.argv", [command, "1"])
    with patch.object(mod, runner, return_value=[]) as run:
        mod.main()
    assert 1 in run.call_args.args


def test_version_is_unknown_when_the_package_is_not_installed() -> None:
    from importlib.metadata import PackageNotFoundError

    with patch.object(_cli, "version", side_effect=PackageNotFoundError):
        assert _cli.package_version() == "unknown"
