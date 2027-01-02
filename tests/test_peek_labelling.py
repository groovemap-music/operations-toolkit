"""F8: the stateful peek says so in `just --list`, in `--help` and in the READMEs, in the same words."""
# ruff: noqa: S603, S607

import importlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from groovemap_operations.debug_message import PEEK_STATE


ROOT = Path(__file__).resolve().parents[1]
COMMANDS = ["check_errors", "check_queues", "debug_message", "healthcheck", "monitor_queues", "system_monitor"]


def _words(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def test_the_sentence_says_the_peek_changes_state_and_delivery_order() -> None:
    assert "Changes state" in PEEK_STATE
    assert "delivery order" in PEEK_STATE


def test_just_list_shows_the_state_change_for_the_peek() -> None:
    if shutil.which("just") is None:
        pytest.skip("just is not installed")
    listing = subprocess.run(["just", "--justfile", str(ROOT / "Justfile"), "--list"], capture_output=True, text=True, check=True).stdout
    (line,) = [line for line in listing.splitlines() if line.strip().startswith("debug-message")]
    assert PEEK_STATE in line
    assert "Avoid on production queues" in line


def test_help_says_it_in_the_same_words(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["groovemap-debug-message", "--help"])
    with pytest.raises(SystemExit) as done:
        importlib.import_module("groovemap_operations.debug_message").main()
    assert done.value.code == 0
    assert PEEK_STATE in _words(capsys.readouterr().out)


@pytest.mark.parametrize("path", ["README.md", "groovemap_operations/README.md"])
def test_the_readmes_say_it_in_the_same_words(path: str) -> None:
    assert PEEK_STATE in _words((ROOT / path).read_text())


@pytest.mark.parametrize("module", COMMANDS)
def test_every_help_points_at_the_configuration_page(module: str, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", [module, "--help"])
    with pytest.raises(SystemExit) as done:
        importlib.import_module(f"groovemap_operations.{module}").main()
    assert done.value.code == 0
    assert "docs/configuration.md" in _words(capsys.readouterr().out)
