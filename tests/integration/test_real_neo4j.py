"""Run the system monitor's Neo4j section against a real Neo4j (``just test-integration``).

Starts the image from ``compose.yml`` in a throwaway container with a fake password, then checks the
count query (``CALL () { ... }``), a wrong password, and a stopped container. Fake credentials only.
"""

from __future__ import annotations

import os
import subprocess
import time
import uuid
from typing import TYPE_CHECKING

import pytest

from groovemap_operations import system_monitor
from groovemap_operations._transport import ObservationError
from tests.integration.images import image_for


if TYPE_CHECKING:
    from collections.abc import Iterator

pytestmark = pytest.mark.integration

IMAGE = os.environ.get("GROOVEMAP_NEO4J_TEST_IMAGE", image_for("neo4j"))
FAKE_PASSWORD = "fake-integration-password-not-real"  # nosec B105
READY_ATTEMPTS = 90  # 3 minutes at 2 s: Neo4j 2026 can take a minute to open Bolt on a CI runner
WRONG_PASSWORD = "fake-wrong-password-not-real"  # nosec B105


def _docker(*arguments: str, check: bool = True, timeout: int = 120) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *arguments], capture_output=True, text=True, check=check, timeout=timeout)  # noqa: S603, S607  # nosec B603 B607


def _cypher(name: str, query: str) -> subprocess.CompletedProcess[str]:
    """Run one statement as the fake admin; the password travels in the environment, not argv."""
    return subprocess.run(  # noqa: S603  # nosec B603
        ["docker", "exec", "-e", "NEO4J_USERNAME=neo4j", "-e", "NEO4J_PASSWORD", name, "cypher-shell", "--format", "plain", query],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
        env={**os.environ, "NEO4J_PASSWORD": FAKE_PASSWORD},
    )


def _ensure_image() -> None:
    if _docker("image", "inspect", IMAGE, check=False).returncode != 0:
        pulled = _docker("pull", "--quiet", IMAGE, check=False, timeout=900)
        if pulled.returncode != 0:
            pytest.fail(f"could not pull {IMAGE}: {(pulled.stderr.strip().splitlines() or ['no error text'])[0]}")


@pytest.fixture(scope="module")
def neo4j(request: pytest.FixtureRequest) -> Iterator[str]:
    _ensure_image()
    name = f"groovemap-ops-it-neo4j-{uuid.uuid4().hex[:8]}"
    # Settings copied from the deployment's neo4j service: the license acceptance and the native-access flag.
    _docker(
        "run", "-d", "--pull", "never", "--name", name,
        "-e", "NEO4J_ACCEPT_LICENSE_AGREEMENT=yes", "-e", "JAVA_TOOL_OPTIONS=--enable-native-access=ALL-UNNAMED",
        "-e", f"NEO4J_AUTH=neo4j/{FAKE_PASSWORD}", IMAGE,
    )  # fmt: skip
    try:
        for _ in range(READY_ATTEMPTS):
            if _cypher(name, "RETURN 1").returncode == 0:
                break
            time.sleep(2)
        else:
            pytest.fail("the Neo4j container did not become ready")
        assert _cypher(name, "CREATE (:Release {id: 1}), (:Release {id: 2}), (:Artist {id: 3})").returncode == 0
        # `neo4j --version` needs no procedure and no login; it is only shown, so a failure is not fatal.
        shown = _docker("exec", name, "neo4j", "--version", check=False)
        version = shown.stdout.strip() or "version unreadable"
        reporter = request.config.pluginmanager.get_plugin("terminalreporter")
        if reporter is not None:
            reporter.write_line(f"integration database: {version} from {IMAGE}")
        yield name
    finally:
        _docker("rm", "-f", "-v", name, check=False)


def test_the_count_query_runs_on_the_real_database(neo4j: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEO4J_CONTAINER", neo4j)
    monkeypatch.setenv("NEO4J_USERNAME", "neo4j")
    monkeypatch.setenv("NEO4J_PASSWORD", FAKE_PASSWORD)
    monkeypatch.delenv("NEO4J_PASSWORD_FILE", raising=False)
    out = system_monitor.check_neo4j_status()
    assert '"Release", 2' in out
    assert '"Artist", 1' in out


def test_a_wrong_password_is_reported_without_printing_either_password(neo4j: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEO4J_CONTAINER", neo4j)
    monkeypatch.setenv("NEO4J_USERNAME", "neo4j")
    monkeypatch.setenv("NEO4J_PASSWORD", WRONG_PASSWORD)
    monkeypatch.delenv("NEO4J_PASSWORD_FILE", raising=False)
    with pytest.raises(ObservationError) as raised:
        system_monitor.check_neo4j_status()
    assert WRONG_PASSWORD not in str(raised.value)
    assert FAKE_PASSWORD not in str(raised.value)


def test_a_stopped_container_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    name = f"groovemap-ops-it-neo4j-stopped-{uuid.uuid4().hex[:8]}"
    _ensure_image()
    _docker("create", "--pull", "never", "--name", name, IMAGE)
    try:
        monkeypatch.setenv("NEO4J_CONTAINER", name)
        monkeypatch.setenv("NEO4J_PASSWORD", FAKE_PASSWORD)
        monkeypatch.delenv("NEO4J_PASSWORD_FILE", raising=False)
        with pytest.raises(ObservationError, match="is not running"):
            system_monitor.check_neo4j_status()
    finally:
        _docker("rm", "-f", "-v", name, check=False)
