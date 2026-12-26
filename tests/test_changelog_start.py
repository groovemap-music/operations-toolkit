"""The first changelog starts at the extraction commit and carries no monorepo history."""
# ruff: noqa: S603, S607

import subprocess
import tomllib
from pathlib import Path

import pytest

from scripts import check_bump_preview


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
    result = subprocess.run(["uv", "run", "--offline", *check_bump_preview.COMMAND], cwd=ROOT, capture_output=True, text=True)
    output = f"{result.stdout}\n{result.stderr}"

    # Each state a preview can be in, matched exactly. Any other status, or any other message, fails.
    if result.returncode == 0:
        entries = {line.removeprefix("- ").split("**: ", 1)[-1] for line in result.stdout.splitlines() if line.startswith("- ")}
        assert check_bump_preview.release_section(result.stdout) is not None, "a preview must print its release section"
        assert not entries & older
        assert entries, "the preview lists this repository's own changes"
    elif result.returncode == check_bump_preview.RELEASE_GAP_EXIT:
        # The release section is written but its tag does not exist yet: there is no preview to list.
        assert all(marker in output for marker in check_bump_preview.RELEASE_GAP_MARKERS), output
    elif result.returncode == check_bump_preview.NO_COMMITS_EXIT:
        # At the release tag: there are no commits since it, so nothing can be listed.
        assert all(marker in output for marker in check_bump_preview.NO_COMMITS_MARKERS), output
    elif result.returncode == check_bump_preview.NOT_ELIGIBLE_EXIT:
        # Commits since the tag exist but none of them bumps the version.
        assert all(marker in output for marker in check_bump_preview.NOT_ELIGIBLE_MARKERS), output
    else:
        pytest.fail(f"unexpected bump-preview status {result.returncode}:\n{output}")
