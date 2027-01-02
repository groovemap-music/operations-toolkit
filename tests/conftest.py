"""Keep the operator's deployment settings out of the tests.

Each test starts from the reference deployment's defaults; a test that needs a setting sets it
with ``monkeypatch``.
"""

from __future__ import annotations

import sys

import pytest


DEPLOYMENT_VARIABLES = (
    "RABBITMQ_HOST",
    "RABBITMQ_PORT",
    "RABBITMQ_VHOST",
    "NEO4J_CONTAINER",
    "POSTGRES_CONTAINER",
    "GROOVEMAP_SERVICES",
    "RABBITMQ_SAMPLE_INTERVAL",
    "RABBITMQ_CONTAINER",
    "RABBITMQ_TLS",
    "RABBITMQ_TLS_CA_FILE",
    "RABBITMQ_ALLOW_PLAINTEXT",
)


@pytest.fixture(autouse=True)
def _default_deployment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in DEPLOYMENT_VARIABLES:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def tty(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the captured stdout claim to be a terminal, with ``NO_COLOR`` unset."""
    del capsys  # requested so that ``sys.stdout`` is the capture object patched below
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setattr(type(sys.stdout), "isatty", lambda _: True)
