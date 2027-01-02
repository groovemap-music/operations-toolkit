"""A fresh clone runs `just check` offline, and only tracked files decide the public boundary."""
# ruff: noqa: S603, S607

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from scripts.check_public_boundary import BoundaryViolation, validate_repository


ROOT = Path(__file__).resolve().parents[1]
AGENT_NOTE = "Local reminder: compare this with the " + "CLAUDE" + ".md file.\n"


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    """Return a fresh git repository holding a copy of every tracked file of this checkout."""
    listed = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z"], capture_output=True, text=True, check=True).stdout
    repo = tmp_path / "checkout"
    for name in filter(None, listed.split("\0")):
        source = ROOT / name
        if source.is_file():
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, repo / name)
    subprocess.run(["git", "init", "--quiet", str(repo)], check=True)
    git(repo, "add", "--all")
    return repo


def test_untracked_local_note_is_ignored(checkout: Path) -> None:
    (checkout / "notes.md").write_text(AGENT_NOTE)
    (checkout / "docs/scratch.md").write_text(AGENT_NOTE + "see runbooks/private.md\n")

    validate_repository(checkout)


def test_tracked_violation_names_the_file_and_rule(checkout: Path) -> None:
    (checkout / "notes.md").write_text(AGENT_NOTE)
    git(checkout, "add", "notes.md")

    with pytest.raises(BoundaryViolation, match=r"^notes\.md: must not name a vendor-specific agent-instructions file$"):
        validate_repository(checkout)


def test_tracked_public_doc_violation_names_the_file_and_rule(checkout: Path) -> None:
    (checkout / "docs/scratch.md").write_text("see runbooks/private.md\n")
    git(checkout, "add", "docs/scratch.md")

    with pytest.raises(BoundaryViolation, match=r"(?m)^docs/scratch\.md: private procedure path$"):
        validate_repository(checkout)


def test_environment_example_violation_names_the_file_and_rule(checkout: Path) -> None:
    example = checkout / "examples/toolkit.env.example"
    example.write_text(example.read_text().replace("RABBITMQ_HOST=rabbitmq.example.test", "RABBITMQ_HOST=queue.example.org"))

    with pytest.raises(BoundaryViolation, match=r"(?m)^examples/toolkit\.env\.example: RABBITMQ_HOST must be the reserved example value"):
        validate_repository(checkout)


@pytest.fixture
def hygiene_repo(tmp_path: Path) -> Path:
    """Return a fresh clone-like repository with this Justfile and workflows and no fetched hygiene script."""
    if shutil.which("just") is None:
        pytest.skip("just is not installed")
    repo = tmp_path / "fresh"
    (repo / ".github").mkdir(parents=True)
    shutil.copy2(ROOT / "Justfile", repo / "Justfile")
    shutil.copytree(ROOT / ".github/workflows", repo / ".github/workflows")
    (repo / "scripts").mkdir()
    shutil.copy2(ROOT / "scripts/verify_automation_pin.py", repo / "scripts/verify_automation_pin.py")
    subprocess.run(["git", "init", "--quiet", str(repo)], check=True)
    return repo


def run_hygiene(repo: Path, *args: str, ci: str | None) -> subprocess.CompletedProcess[str]:
    env = {key: value for key, value in os.environ.items() if key != "CI"}
    if ci is not None:
        env["CI"] = ci
    return subprocess.run(
        ["just", "--justfile", str(repo / "Justfile"), "--working-directory", str(repo), "hygiene", *args],
        capture_output=True,
        text=True,
        env=env,
    )


def test_check_runs_hygiene_as_optional() -> None:
    assert re.search(r'^check: .*\(hygiene "--optional" "--base" "origin/main"\)$', (ROOT / "Justfile").read_text(), flags=re.MULTILINE)


@pytest.mark.parametrize("ci", [None, "", "false", "0"])
def test_missing_hygiene_script_warns_and_skips_locally(hygiene_repo: Path, ci: str | None) -> None:
    result = run_hygiene(hygiene_repo, "--optional", "--base", "origin/main", ci=ci)

    assert result.returncode == 0, result.stderr
    assert "WARNING publication hygiene for " in result.stderr
    assert "skipped it; CI requires it. Run: just hygiene --fetch" in result.stderr


@pytest.mark.parametrize("ci", ["true", "1"])
def test_missing_hygiene_script_fails_under_ci(hygiene_repo: Path, ci: str) -> None:
    result = run_hygiene(hygiene_repo, "--optional", "--base", "origin/main", ci=ci)

    assert result.returncode == 2
    assert "ERROR publication hygiene for " in result.stderr
    assert "WARNING" not in result.stderr


def test_direct_hygiene_run_still_requires_the_script(hygiene_repo: Path) -> None:
    """The release gate's `just hygiene --history` must fail closed, even locally."""
    result = run_hygiene(hygiene_repo, "--history", ci=None)

    assert result.returncode == 2
    assert "ERROR publication hygiene for " in result.stderr


def test_fetched_hygiene_script_runs_without_the_optional_flag(hygiene_repo: Path) -> None:
    pin = re.search(r"reusable-ci\.yml@([0-9a-f]{40})", (hygiene_repo / ".github/workflows/ci.yml").read_text())
    assert pin, ".github/workflows/ci.yml: reusable-ci.yml must be pinned to a full commit SHA"
    cache = hygiene_repo / ".git/publication-hygiene"
    cache.mkdir()
    (cache / f"{pin.group(1)}.py").write_text("import sys\nprint(sys.argv[1:])\nraise SystemExit(7)\n")
    (cache / f"{pin.group(1)}.py.verified").touch()

    result = run_hygiene(hygiene_repo, "--optional", "--base", "origin/main", ci=None)

    assert result.returncode == 7, result.stderr
    assert result.stdout.strip() == "['--base', 'origin/main']"


@pytest.fixture
def failing_fetch_env(tmp_path: Path) -> dict[str, str]:
    """An environment where ``uv`` is a recorder and every git network transport is refused."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_uv = bin_dir / "uv"
    fake_uv.write_text(f'#!/bin/sh\necho "$@" >> "{tmp_path}/uv-calls"\n')
    fake_uv.chmod(0o755)
    return {
        **{key: value for key, value in os.environ.items() if key != "CI"},
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "GIT_ALLOW_PROTOCOL": "file",  # the fetch cannot reach any remote
    }


def run_setup(repo: Path, env: dict[str, str], *, ci: str | None) -> subprocess.CompletedProcess[str]:
    if ci is not None:
        env = {**env, "CI": ci}
    return subprocess.run(
        ["just", "--justfile", str(repo / "Justfile"), "--working-directory", str(repo), "setup"], capture_output=True, text=True, env=env
    )


@pytest.mark.parametrize("ci", [None, "", "false", "0"])
def test_a_failed_hygiene_fetch_still_installs_the_environment_and_says_what_is_missing(
    hygiene_repo: Path, failing_fetch_env: dict[str, str], tmp_path: Path, ci: str | None
) -> None:
    """F4: `just setup` used to stop at the fetch and never run `uv sync`."""
    result = run_setup(hygiene_repo, failing_fetch_env, ci=ci)

    assert result.returncode == 0, result.stderr
    assert (tmp_path / "uv-calls").read_text().strip() == "sync --dev --frozen"
    assert "WARNING the environment is installed" in result.stderr
    assert "script 'just check' runs" in result.stderr
    assert "just hygiene --fetch" in result.stderr


@pytest.mark.parametrize("ci", ["true", "1"])
def test_a_failed_hygiene_fetch_still_fails_setup_under_ci(hygiene_repo: Path, failing_fetch_env: dict[str, str], tmp_path: Path, ci: str) -> None:
    result = run_setup(hygiene_repo, failing_fetch_env, ci=ci)

    assert result.returncode == 1
    assert "ERROR publication hygiene could not be fetched; CI requires it." in result.stderr
    assert (tmp_path / "uv-calls").read_text().strip() == "sync --dev --frozen"  # installed first, then the failure
