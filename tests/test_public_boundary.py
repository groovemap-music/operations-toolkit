"""Regression tests for the public toolkit documentation boundary."""
# ruff: noqa: S603, S607

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.check_public_boundary import find_prohibited_material, validate_repository


@pytest.mark.parametrize(
    "private_text",
    [
        "source: /Users/example/work/private-config",
        "customer_id=customer-123",
        "evidence from SEV-1234",
        "endpoint: https://queue.ops.internal",
        "endpoint: http://10.20.30.40",
        "see runbooks/database.md",
        "remove .planning/private-notes.md",
        "PASSWORD=not-a-placeholder",
    ],
)
def test_private_operational_material_is_rejected(tmp_path: Path, private_text: str) -> None:
    candidate = tmp_path / "candidate.md"
    candidate.write_text(private_text)

    assert find_prohibited_material([candidate])


def test_current_repository_satisfies_public_boundary() -> None:
    validate_repository()


def test_history_rehearsal_is_backed_up_non_mutating_and_fail_closed() -> None:
    rehearsal = (Path(__file__).resolve().parents[1] / "scripts/rehearse-history-sanitization.sh").read_text()

    for marker in (
        "clone --quiet --mirror --no-local",
        "bundle create",
        "bundle verify",
        "filter-repo --force --invert-paths",
        "--path .planning/",
        "--path docs/superpowers/plans/",
        "--path docs/superpowers/specs/",
        "fsck --full --strict",
        "rev-list --objects --all",
        "gitleaks git",
        "trufflehog git",
        "remote-cutover-approved=false",
        "public-visibility-approved=false",
    ):
        assert marker in rehearsal
    for forbidden in ("git push", "--force-with-lease", "remote set-url"):
        assert forbidden not in rehearsal


def test_release_gate_scans_full_history_and_allowlist_is_reviewed() -> None:
    root = Path(__file__).resolve().parents[1]

    assert 'release-dry-run: check (hygiene "--history")' in (root / "Justfile").read_text()
    entries = [
        line.strip() for line in (root / ".publication-hygiene-allowlist").read_text().splitlines() if line.strip() and not line.startswith("#")
    ]
    assert entries == ["docs/extraction.md"]


def test_allowlisted_extraction_doc_still_passes_hygiene_rules(tmp_path: Path) -> None:
    """Run the pinned publication-hygiene rules over the file's current text, with no allowlist."""
    root = Path(__file__).resolve().parents[1]
    common = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--path-format=absolute", "--git-common-dir"], capture_output=True, text=True, check=True
    ).stdout.strip()
    scripts = sorted((Path(common) / "publication-hygiene").glob("*.py"))
    if not scripts:
        pytest.skip("publication-hygiene script not fetched; run: just hygiene --fetch")
    repo = tmp_path / "repo"
    (repo / "docs").mkdir(parents=True)
    shutil.copy(root / "docs/extraction.md", repo / "docs/extraction.md")
    subprocess.run(["git", "init", "--quiet", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "docs/extraction.md"], check=True)
    empty = tmp_path / "empty-allowlist"
    empty.write_text("")

    result = subprocess.run(
        [sys.executable, "-I", "-B", str(scripts[-1]), "--repo", str(repo), "--allowlist", str(empty)], capture_output=True, text=True
    )

    assert result.returncode == 0, result.stderr


#: The one blob of docs/extraction.md that carries a workstation path (commit 15be6ff). The allowlist can
#: only name a path, so this test is what keeps the exemption to that blob.
EXEMPT_EXTRACTION_BLOB = "aff440554f5c3a45e84311825c08df07164f70eb"


def test_only_the_reviewed_historic_blob_of_the_extraction_doc_needs_the_exemption(tmp_path: Path) -> None:
    """Scan every version of docs/extraction.md with no allowlist; only the recorded blob may fail."""
    root = Path(__file__).resolve().parents[1]
    common = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--path-format=absolute", "--git-common-dir"], capture_output=True, text=True, check=True
    ).stdout.strip()
    scripts = sorted((Path(common) / "publication-hygiene").glob("*.py"))
    if not scripts:
        pytest.skip("publication-hygiene script not fetched; run: just hygiene --fetch")
    commits = subprocess.run(
        ["git", "-C", str(root), "log", "--format=%H", "--", "docs/extraction.md"], capture_output=True, text=True, check=True
    ).stdout.split()
    blobs = set()
    for commit in commits:
        shown = subprocess.run(["git", "-C", str(root), "rev-parse", f"{commit}:docs/extraction.md"], capture_output=True, text=True)
        if shown.returncode == 0:  # a commit that deleted the file has no blob
            blobs.add(shown.stdout.strip())
    if EXEMPT_EXTRACTION_BLOB not in blobs:
        pytest.skip("history is shallow or was rewritten: the exempt blob is not reachable")
    empty = tmp_path / "empty-allowlist"
    empty.write_text("")
    failing = set()
    for blob in sorted(blobs):
        repo = tmp_path / blob
        (repo / "docs").mkdir(parents=True)
        content = subprocess.run(["git", "-C", str(root), "cat-file", "blob", blob], capture_output=True, check=True).stdout
        (repo / "docs/extraction.md").write_bytes(content)
        subprocess.run(["git", "init", "--quiet", str(repo)], check=True)
        subprocess.run(["git", "-C", str(repo), "add", "docs/extraction.md"], check=True)
        result = subprocess.run(
            [sys.executable, "-I", "-B", str(scripts[-1]), "--repo", str(repo), "--allowlist", str(empty)], capture_output=True, text=True
        )
        if result.returncode != 0:
            failing.add(blob)
    assert failing == {EXEMPT_EXTRACTION_BLOB}
