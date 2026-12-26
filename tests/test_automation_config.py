"""Regression tests for the repository-owned automation contract."""

from pathlib import Path

from scripts.check_automation import validate_repository


RELEASE_WORKFLOW = Path(__file__).resolve().parents[1] / ".github/workflows/release.yml"

# Permissions that groovemap-music/automation's reusable-release.yml declares at the commit this
# repository pins (8e00573c94eac5e4f9a5cad6b989b51f6572fde5, v0.1.0). GitHub refuses to start a caller
# whose workflow grants less than the called workflow requests, even when no image is published, so a
# repository without an image still grants packages: write. Update this set with the pin, from that file.
REQUIRED_RELEASE_PERMISSIONS = {
    "attestations": "write",
    "contents": "read",
    "id-token": "write",
    "packages": "write",
}
LEVELS = {"none": 0, "read": 1, "write": 2}


def granted_permissions(workflow: str) -> dict[str, str]:
    """Return the top-level `permissions:` block of a workflow, without a YAML dependency."""
    lines = workflow.splitlines()
    start = lines.index("permissions:")
    granted: dict[str, str] = {}
    for line in lines[start + 1 :]:
        if line and not line.startswith(" "):
            break
        key, _, value = line.strip().partition(":")
        if key:
            granted[key] = value.strip()
    return granted


def test_repository_automation_is_complete_and_immutable() -> None:
    validate_repository()


def test_release_workflow_grants_at_least_the_shared_workflow_permissions() -> None:
    granted = granted_permissions(RELEASE_WORKFLOW.read_text())
    short = {
        name: f"{granted.get(name, 'none')} < {level}"
        for name, level in REQUIRED_RELEASE_PERMISSIONS.items()
        if LEVELS[granted.get(name, "none")] < LEVELS[level]
    }
    assert not short, f"release.yml grants less than reusable-release.yml requires: {short}"
