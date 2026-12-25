"""The documented operator run route works from the deployment's Compose project directory.

Docker Compose resolves its project from the current directory, so the commands must run where
the operator is, while still using this checkout's environment.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess  # nosec B404
from pathlib import Path

import pytest


REPOSITORY = Path(__file__).resolve().parents[1]
JUSTFILE = REPOSITORY / "Justfile"
OPERATOR_RECIPES = {
    "check-errors": ("groovemap-check-errors", ["5"]),
    "check-queues": ("groovemap-check-queues", []),
    "debug-message": ("groovemap-debug-message", ["releases", "graphinator"]),
    "healthcheck": ("groovemap-healthcheck", ["catalog-api"]),
    "monitor-queues": ("groovemap-monitor-queues", ["10"]),
    "system-monitor": ("groovemap-system-monitor", []),
}
DOCUMENTS = [REPOSITORY / "README.md", REPOSITORY / "groovemap_operations" / "README.md", *sorted((REPOSITORY / "docs").glob("*.md"))]
STUB_UV = """#!/usr/bin/env bash
printf '%s\\n' "$PWD" "$@" > "$UV_STUB_LOG"
"""


@pytest.mark.parametrize("recipe", sorted(OPERATOR_RECIPES))
def test_operator_recipe_runs_in_the_invocation_directory_with_the_checkout_environment(recipe: str, tmp_path: Path) -> None:
    just = shutil.which("just")
    if just is None:
        pytest.skip("just is not on PATH; `just check` provides it")
    command, arguments = OPERATOR_RECIPES[recipe]
    stub_directory = tmp_path / "bin"
    stub_directory.mkdir()
    stub = stub_directory / "uv"
    stub.write_text(STUB_UV)
    stub.chmod(0o755)
    deployment = tmp_path / "deployment"
    deployment.mkdir()
    log = tmp_path / "uv.log"
    environment = {**os.environ, "PATH": f"{stub_directory}{os.pathsep}{os.environ['PATH']}", "UV_STUB_LOG": str(log)}

    subprocess.run([just, "--justfile", str(JUSTFILE), recipe, *arguments], cwd=deployment, env=environment, check=True, capture_output=True)  # noqa: S603

    working_directory, *uv_arguments = log.read_text().splitlines()
    assert Path(working_directory).resolve() == deployment.resolve()
    assert uv_arguments[:2] == ["run", "--project"]
    assert Path(uv_arguments[2]).resolve() == REPOSITORY
    assert uv_arguments[3:] == [command, *arguments]


@pytest.mark.parametrize("document", DOCUMENTS, ids=lambda path: str(path.relative_to(REPOSITORY)))
def test_documented_commands_name_the_checkout_explicitly(document: Path) -> None:
    bare_runs = re.findall(r"uv run (?!--project )\S*groovemap-[a-z-]+", document.read_text())

    assert bare_runs == [], "outside the checkout a bare `uv run` cannot find the commands; use `uv run --project`"


def test_command_reference_names_the_marks_a_peek_leaves() -> None:
    reference = (REPOSITORY / "groovemap_operations" / "README.md").read_text()
    section = reference.split("## `groovemap-debug-message", 1)[1].split("\n## ", 1)[0]
    assert "redelivered" in section
    assert "x-acquired-count" in section
    assert "delivery-limit" in section
    assert "x-delivery-count" in section
