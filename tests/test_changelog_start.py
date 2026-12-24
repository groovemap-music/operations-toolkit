"""The first changelog starts at the extraction commit and carries no monorepo history."""
# ruff: noqa: S603, S607

import subprocess
import tomllib
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
START = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["commitizen"].get("changelog_start_rev", "")


def git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(ROOT), *args], check=True, capture_output=True, text=True).stdout


def test_start_revision_is_a_full_sha() -> None:
    assert len(START) == 40
    assert set(START) <= set("0123456789abcdef")


def test_bump_preview_lists_no_commit_from_before_the_start() -> None:
    if subprocess.run(["git", "-C", str(ROOT), "cat-file", "-e", f"{START}^{{commit}}"], capture_output=True).returncode:
        pytest.skip("the extraction commit is not in this clone")
    older = {subject.split(": ", 1)[-1] for subject in git("log", "--format=%s", START).splitlines()}
    preview = subprocess.run(
        ["uv", "run", "--offline", "cz", "bump", "--dry-run", "--changelog", "--yes", "--check-consistency"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    entries = {line.removeprefix("- ").split("**: ", 1)[-1] for line in preview.splitlines() if line.startswith("- ")}
    assert not entries & older
    assert entries, "the preview lists this repository's own changes"
