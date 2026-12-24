"""Tests for secret-file and environment lookup precedence."""

from typing import TYPE_CHECKING

import pytest

from groovemap_operations.secrets import get_secret


if TYPE_CHECKING:
    from pathlib import Path


def test_file_value_takes_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    secret_file = tmp_path / "password"
    secret_file.write_text("from-file\n")
    monkeypatch.setenv("EXAMPLE_SECRET", "from-env")
    monkeypatch.setenv("EXAMPLE_SECRET_FILE", str(secret_file))
    assert get_secret("EXAMPLE_SECRET") == "from-file"


def test_environment_and_default_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EXAMPLE_SECRET_FILE", raising=False)
    monkeypatch.setenv("EXAMPLE_SECRET", "from-env")
    assert get_secret("EXAMPLE_SECRET") == "from-env"
    monkeypatch.delenv("EXAMPLE_SECRET", raising=False)
    assert get_secret("EXAMPLE_SECRET", "fallback") == "fallback"


def test_unreadable_file_does_not_fall_back(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EXAMPLE_SECRET", "must-not-be-used")
    monkeypatch.setenv("EXAMPLE_SECRET_FILE", "/path/that/does/not/exist")
    with pytest.raises(ValueError, match="Cannot read secret file"):
        get_secret("EXAMPLE_SECRET")


def test_redact_secrets_masks_url_passwords_and_key_value_pairs() -> None:
    from groovemap_operations.secrets import redact_secrets

    assert redact_secrets("Cannot reach bolt://neo4j:FAKE-pw@db:7687") == "Cannot reach bolt://neo4j:***@db:7687"
    assert redact_secrets("amqp://u:p%40ss@mq/vhost ok") == "amqp://u:***@mq/vhost ok"
    assert redact_secrets("NEO4J_PASSWORD=FAKE x") == "NEO4J_PASSWORD=*** x"
    assert redact_secrets('{"token": "FAKE-t", "n": 1}') == '{"token": ***, "n": 1}'
    assert redact_secrets("plain ERROR line, host db:7687") == "plain ERROR line, host db:7687"
