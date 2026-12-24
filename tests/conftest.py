"""Keep the operator's deployment settings out of the tests.

Each test starts from the reference deployment's defaults; a test that needs a setting sets it
with ``monkeypatch``.
"""

from __future__ import annotations

import pytest


DEPLOYMENT_VARIABLES = (
    "RABBITMQ_HOST",
    "RABBITMQ_PORT",
    "RABBITMQ_VHOST",
    "NEO4J_CONTAINER",
    "POSTGRES_CONTAINER",
    "GROOVEMAP_SERVICES",
    "RABBITMQ_SAMPLE_INTERVAL",
)


@pytest.fixture(autouse=True)
def _default_deployment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in DEPLOYMENT_VARIABLES:
        monkeypatch.delenv(name, raising=False)
