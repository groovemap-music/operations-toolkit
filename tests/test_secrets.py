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


@pytest.mark.parametrize(
    ("line", "secret"),
    [
        ("headers={'Authorization': 'Bearer FAKE-bearer-tok-123'}", "FAKE-bearer-tok-123"),
        ("Authorization: Basic RkFLRS1iYXNpYzpwdw==", "RkFLRS1iYXNpYzpwdw"),
        ("sent Bearer FAKE-bearer-tok-123 to api", "FAKE-bearer-tok-123"),
        ("sent Basic RkFLRS1iYXNpYzpwdw== to api", "RkFLRS1iYXNpYzpwdw"),
        ("NEO4J_AUTH=neo4j/FAKE-auth-pw", "FAKE-auth-pw"),
        ("aws_secret_access_key: FAKE-aws-secret2", "FAKE-aws-secret2"),
        ("passphrase=FAKE-passphrase", "FAKE-passphrase"),
        ("private_key=FAKE-private-key", "FAKE-private-key"),
        ("apiKey=FAKE-camel-key", "FAKE-camel-key"),
        ("http://FAKE-token-only@host/path", "FAKE-token-only"),
        ("amqp://user:FAKE-p@ss-pw@rabbit", "FAKE-p@ss-pw"),
        ("amqp://user:FAKE-p@ss-pw@rabbit", "ss-pw"),
        ("password: FAKE multi word pw", "multi"),
        ("password: FAKE multi word pw", "FAKE"),
        ("credentials: user 'neo4j' pass 'FAKE-pass-word'", "FAKE-pass-word"),
        ("FATAL: PGPASSWORD FAKE-space-pw rejected", "FAKE-space-pw"),
    ],
)
def test_redact_secrets_masks_common_credential_shapes(line: str, secret: str) -> None:
    from groovemap_operations.secrets import redact_secrets

    assert secret not in redact_secrets(line)


def test_redact_secrets_keeps_context_and_ordinary_text() -> None:
    from groovemap_operations.secrets import redact_secrets

    assert redact_secrets("amqp://user:FAKE-p@ss-pw@rabbit:5672/v") == "amqp://user:***@rabbit:5672/v"
    assert redact_secrets("http://FAKE-token-only@host/path") == "http://***@host/path"
    assert redact_secrets("password=FAKE&next=1") == "password=***&next=1"
    for plain in ("Basic authentication failed", "primary_key: id", "see http://host/a@b", "monkey see"):
        assert redact_secrets(plain) == plain


@pytest.mark.parametrize(
    ("line", "secret"),
    [
        ("DB_PASS=FAKEx", "FAKEx"),
        ('msg "{\\"password\\": \\"FAKEx\\"}"', "FAKEx"),
        ("password='it\\'s FAKEx'", "FAKEx"),
        ("password='it\\'s FAKEx'", "s FAKEx"),
        ('password=b"FAKEx"', "FAKEx"),
        ('password="""FAKEx"""', "FAKEx"),
        ("client_secret => FAKEx", "FAKEx"),
        ("run --password FAKEx now", "FAKEx"),
        ("Cookie: session=FAKEx; other=FAKEy", "FAKEy"),
        ("Set-Cookie: sid=FAKEx; Path=/", "FAKEx"),
        ("jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJGQUtFIn0.FAKEsig-123 end", "FAKEsig"),
        ("jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJGQUtFIn0.FAKEsig-123 end", "eyJzdWIi"),
        ("Authorization: ApiKey FAKEx", "FAKEx"),
        ("Authorization: AWS4-HMAC-SHA256 Credential=FAKEx/2026", "FAKEx"),
        ("Authorization: Discogs key=FAKEk, secret=FAKEs", "FAKEk"),
        ("Authorization: Discogs key=FAKEk, secret=FAKEs", "FAKEs"),
        ('Authorization: OAuth oauth_consumer_key="FAKEk", oauth_token="FAKEt", oauth_signature="FAKEs%26FAKEt"', "FAKEk"),
        ('Authorization: OAuth oauth_consumer_key="FAKEk", oauth_token="FAKEt", oauth_signature="FAKEs%26FAKEt"', "FAKEs"),
        ("password=ab,FAKEcd", "FAKEcd"),
        ("NEO4J_PASSWORD = FAKEx", "FAKEx"),
        ("API_TOKEN : FAKEx", "FAKEx"),
        ("GROOVEMAP_NEO4J_AUTH=neo/FAKEx", "FAKEx"),
        ("NEO4J_AUTH: neo/FAKEx", "FAKEx"),
        ('{"NEO4J_AUTH": "neo/FAKEx"}', "FAKEx"),
    ],
)
def test_redact_secrets_masks_the_whole_secret(line: str, secret: str) -> None:
    from groovemap_operations.secrets import redact_secrets

    assert secret not in redact_secrets(line)


def test_redact_secrets_keeps_what_follows_a_header_in_a_dict() -> None:
    from groovemap_operations.secrets import redact_secrets

    out = redact_secrets("headers={'Authorization': 'ApiKey FAKEx', 'Accept': 'json'}")
    assert "FAKEx" not in out
    assert "'Accept': 'json'" in out
    assert redact_secrets("password=FAKE, user=bob") == "password=***, user=bob"


@pytest.mark.parametrize(
    "plain",
    [
        "foreign_key: releases.id",
        "routing_key=artists",
        "cache_key=release:42",
        "Basic checks completed for 12 rows",
        "tokens=12",
        "KeyError: 'artists'",
        'password authentication failed for user "groovemap"',
        "bypass: enabled",
    ],
)
def test_redact_secrets_leaves_ordinary_lines(plain: str) -> None:
    from groovemap_operations.secrets import redact_secrets

    assert redact_secrets(plain) == plain


def test_redact_secrets_is_linear_on_long_inputs() -> None:
    import time

    from groovemap_operations.secrets import redact_secrets

    inputs = [
        "a" * 200000,
        "a_" * 100000 + "key",
        "http://" * 30000,
        "password=" * 20000,
        "password='" + "\\" * 100000,
        "password='" * 20000,
        "--" + "-" * 100000,
        "eyJ" * 50000,
        "Authorization:" * 20000,
        "PASSWORD " * 20000,
        "bearer " * 20000,
    ]
    start = time.monotonic()
    for text in inputs:
        redact_secrets(text)
    assert time.monotonic() - start < 20
