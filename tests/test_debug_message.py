"""Tests for groovemap_operations/debug_message.py — the queue message peeker/analyzer."""

from __future__ import annotations

import json
import socket
from unittest.mock import MagicMock, patch

import pika.exceptions
import pytest
from pika.adapters.utils.connection_workflow import AMQPConnectorSocketConnectError

from groovemap_operations import debug_message


def _fake_connection(body: bytes | None) -> MagicMock:
    """Build a pika BlockingConnection mock; ``body=None`` means empty queue."""
    connection = MagicMock()
    connection.is_closed = False
    channel = MagicMock()
    connection.channel.return_value = channel
    if body is None:
        channel.basic_get.return_value = (None, None, None)
    else:
        method = MagicMock()
        method.delivery_tag = 42
        channel.basic_get.return_value = (method, MagicMock(), body)
    return connection


# --------------------------------------------------------------------------- #
# get_message_from_queue
# --------------------------------------------------------------------------- #
def test_get_message_returns_and_requeues() -> None:
    conn = _fake_connection(json.dumps({"id": "1", "title": "x"}).encode())
    with patch.object(debug_message.pika, "BlockingConnection", return_value=conn):
        msg = debug_message.get_message_from_queue("q", username="u", password="p")  # noqa: S106

    assert msg == {"id": "1", "title": "x"}
    channel = conn.channel.return_value
    channel.basic_nack.assert_called_once_with(delivery_tag=42, requeue=True)
    conn.close.assert_called_once()


def test_get_message_requeues_before_reporting_malformed_json() -> None:
    conn = _fake_connection(b"not-json")
    with (
        patch.object(debug_message.pika, "BlockingConnection", return_value=conn),
        pytest.raises(debug_message.MessagePeekError, match=r"^message body is not JSON \(JSONDecodeError: "),
    ):
        debug_message.get_message_from_queue("q", username="u", password="p")  # noqa: S106

    channel = conn.channel.return_value
    channel.basic_nack.assert_called_once_with(delivery_tag=42, requeue=True)
    conn.close.assert_called_once()


def test_get_message_rejects_a_json_body_that_is_not_an_object() -> None:
    conn = _fake_connection(b"[1, 2]")
    with (
        patch.object(debug_message.pika, "BlockingConnection", return_value=conn),
        pytest.raises(debug_message.MessagePeekError, match="message body is a JSON list, not an object"),
    ):
        debug_message.get_message_from_queue("q", username="u", password="p")  # noqa: S106


def test_get_message_closes_without_nacking_a_missing_delivery_tag() -> None:
    conn = _fake_connection(b'{"id": "1"}')
    channel = conn.channel.return_value
    channel.basic_get.return_value[0].delivery_tag = None
    with (
        patch.object(debug_message.pika, "BlockingConnection", return_value=conn),
        pytest.raises(debug_message.MessagePeekError, match="missing a delivery tag"),
    ):
        debug_message.get_message_from_queue("q", username="u", password="p")  # noqa: S106

    channel.basic_nack.assert_not_called()
    conn.close.assert_called_once()


def test_get_message_empty_queue() -> None:
    conn = _fake_connection(None)
    with patch.object(debug_message.pika, "BlockingConnection", return_value=conn):
        assert debug_message.get_message_from_queue("q") is None
    conn.close.assert_called_once()


def test_get_message_handles_exception() -> None:
    with (
        patch.object(debug_message.pika, "BlockingConnection", side_effect=RuntimeError("nope")),
        pytest.raises(debug_message.MessagePeekError, match=r"^RuntimeError: nope$"),
    ):
        debug_message.get_message_from_queue("q")


# The broker failures from the evidence, shaped as pika 1.5 raises them. A refused port
# gives an AMQPConnectionError whose str() is empty; the cause is only in its args.
_REFUSED = pika.exceptions.AMQPConnectionError(
    AMQPConnectorSocketConnectError(ConnectionRefusedError(61, "Connection refused"), host="localhost", port=5672),
)
_REFUSED_TEXT = "AMQPConnectionError: AMQPConnectorSocketConnectError: ConnectionRefusedError(61, 'Connection refused') (host='localhost', port=5672)"
_LOGIN_REFUSED = pika.exceptions.ProbableAuthenticationError(
    pika.exceptions.ConnectionClosedByBroker(403, "ACCESS_REFUSED - Login was refused using authentication mechanism PLAIN."),
)
_NO_QUEUE = pika.exceptions.ChannelClosedByBroker(404, "NOT_FOUND - no queue 'groovemap-discogs-graphinator-releases' in vhost '/'")


_FAKE_PASSWORD = "FAKE-pw-not-real"


class _EmptyText(Exception):
    def __str__(self) -> str:
        return ""


def test_refused_connection_error_has_no_text_of_its_own() -> None:
    """Pins why the type and args are needed: this is the "Error: " (empty) line in the evidence."""
    assert str(_REFUSED) == ""


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (_REFUSED, _REFUSED_TEXT),
        (_LOGIN_REFUSED, "ProbableAuthenticationError: (403, 'ACCESS_REFUSED - Login was refused"),
        (_NO_QUEUE, "ChannelClosedByBroker: (404, \"NOT_FOUND - no queue 'groovemap-discogs-graphinator-releases'"),
        (_EmptyText(), "_EmptyText"),
    ],
)
def test_get_message_names_the_broker_failure(error: Exception, expected: str) -> None:
    with (
        patch.object(debug_message.pika, "BlockingConnection", side_effect=error),
        pytest.raises(debug_message.MessagePeekError) as raised,
    ):
        debug_message.get_message_from_queue("q", username="u", password=_FAKE_PASSWORD)
    assert str(raised.value).startswith(expected)


def _closed_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
    return port


@pytest.mark.filterwarnings("ignore:BlockingConnection is deprecated:DeprecationWarning")
def test_get_message_names_a_real_refused_connection() -> None:
    """Real pika against a closed loopback port: the evidence's "broker port closed" case."""
    port = _closed_port()
    with pytest.raises(debug_message.MessagePeekError) as raised:
        debug_message.get_message_from_queue("q", host="127.0.0.1", username="u", password=_FAKE_PASSWORD, port=port)
    assert str(raised.value).startswith("AMQPConnectionError: AMQPConnectorSocketConnectError: ConnectionRefusedError(")
    assert f"port={port}" in str(raised.value)


@pytest.mark.filterwarnings("ignore:BlockingConnection is deprecated:DeprecationWarning")
def test_main_connects_to_the_configured_broker_not_localhost_5672(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """The evidence: the CLI could not leave localhost:5672. Real pika now dials RABBITMQ_HOST:RABBITMQ_PORT."""
    port = _closed_port()
    monkeypatch.setenv("RABBITMQ_HOST", "127.0.0.1")
    monkeypatch.setenv("RABBITMQ_PORT", str(port))
    monkeypatch.setenv("RABBITMQ_PASSWORD", _FAKE_PASSWORD)
    monkeypatch.setattr(debug_message.sys, "argv", ["debug_message.py", "releases"])
    with pytest.raises(SystemExit) as exc:
        debug_message.main()
    assert exc.value.code == 1
    captured = capsys.readouterr()
    assert f"Broker: 127.0.0.1:{port}, vhost '/'" in captured.out
    assert f"host='127.0.0.1', port={port}" in captured.err
    assert "5672" not in captured.err


def _connection_parameters(connect: MagicMock) -> pika.ConnectionParameters:
    parameters: pika.ConnectionParameters = connect.call_args.args[0]
    return parameters


def test_get_message_defaults_to_localhost_5672_and_the_default_vhost() -> None:
    with patch.object(debug_message.pika, "BlockingConnection", return_value=_fake_connection(None)) as connect:
        debug_message.get_message_from_queue("q", username="u", password="p")  # noqa: S106
    parameters = _connection_parameters(connect)
    assert (parameters.host, parameters.port, parameters.virtual_host) == ("localhost", 5672, "/")


def test_get_message_reads_the_broker_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RABBITMQ_HOST", "rabbitmq.example.test")
    monkeypatch.setenv("RABBITMQ_PORT", "5673")
    monkeypatch.setenv("RABBITMQ_VHOST", "groovemap")
    with patch.object(debug_message.pika, "BlockingConnection", return_value=_fake_connection(None)) as connect:
        debug_message.get_message_from_queue("q", username="u", password="p")  # noqa: S106
    parameters = _connection_parameters(connect)
    assert (parameters.host, parameters.port, parameters.virtual_host) == ("rabbitmq.example.test", 5673, "groovemap")


def test_get_message_arguments_override_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RABBITMQ_HOST", "rabbitmq.example.test")
    monkeypatch.setenv("RABBITMQ_PORT", "5673")
    monkeypatch.setenv("RABBITMQ_VHOST", "groovemap")
    with patch.object(debug_message.pika, "BlockingConnection", return_value=_fake_connection(None)) as connect:
        debug_message.get_message_from_queue("q", host="other.example.test", username="u", password="p", virtual_host="staging")  # noqa: S106
    parameters = _connection_parameters(connect)
    assert (parameters.host, parameters.port, parameters.virtual_host) == ("other.example.test", 5673, "staging")


def test_get_message_reports_an_unusable_port_without_connecting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RABBITMQ_PORT", "amqp")
    with (
        patch.object(debug_message.pika, "BlockingConnection") as connect,
        pytest.raises(debug_message.MessagePeekError, match=r"^RABBITMQ_PORT must be a port number from 1 to 65535, not 'amqp'$"),
    ):
        debug_message.get_message_from_queue("q", username="u", password="p")  # noqa: S106
    connect.assert_not_called()


def test_main_exits_one_line_on_an_unusable_port(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("RABBITMQ_PORT", "70000")
    monkeypatch.setattr(debug_message.sys, "argv", ["debug_message.py", "releases"])
    with patch.object(debug_message.pika, "BlockingConnection") as connect, pytest.raises(SystemExit) as exc:
        debug_message.main()
    assert exc.value.code == 1
    connect.assert_not_called()
    captured = capsys.readouterr()
    assert captured.err == "Error: RABBITMQ_PORT must be a port number from 1 to 65535, not '70000'\n"
    assert "Debugging Queue" not in captured.out


def test_get_message_failure_never_contains_the_password() -> None:
    fake_password = _FAKE_PASSWORD
    error = RuntimeError(f"login u:{fake_password} refused")
    with (
        patch.object(debug_message.pika, "BlockingConnection", side_effect=error),
        pytest.raises(debug_message.MessagePeekError) as raised,
    ):
        debug_message.get_message_from_queue("q", username="u", password=fake_password)
    assert fake_password not in str(raised.value)
    assert str(raised.value) == "RuntimeError: login u:*** refused"


def test_get_message_skips_close_when_already_closed() -> None:
    conn = _fake_connection(json.dumps({"id": "1"}).encode())
    conn.is_closed = True
    with patch.object(debug_message.pika, "BlockingConnection", return_value=conn):
        debug_message.get_message_from_queue("q")
    conn.close.assert_not_called()


# --------------------------------------------------------------------------- #
# analyze_message
# --------------------------------------------------------------------------- #
def test_analyze_message_none(capsys) -> None:
    debug_message.analyze_message(None, "masters", "discogs")
    assert "No message available in queue" in capsys.readouterr().out


def test_analyze_masters_complete(capsys) -> None:
    message = {
        "id": "123",
        "title": "A Record",
        "sha256": "abcdef0123456789abcdef",
        "genres": ["rock"],
        "artists": {"name": "artist"},
        "year": 1999,
    }
    debug_message.analyze_message(message, "masters", "discogs")
    out = capsys.readouterr().out
    assert "Message ID: 123" in out
    assert "✓ title" in out
    assert "✓ genres" in out  # list optional field
    assert "✓ artists" in out  # dict optional field
    assert "- members: not present" not in out  # members not an optional for masters
    assert "No obvious issues detected" in out


def test_analyze_masters_missing_required(capsys) -> None:
    debug_message.analyze_message({"title": "no id here"}, "masters", "discogs")
    out = capsys.readouterr().out
    assert "✗ id: MISSING" in out
    assert "Missing required fields: id, sha256" in out


def test_analyze_masters_nested_artist_issues(capsys) -> None:
    message = {
        "id": "1",
        "title": "t",
        "sha256": "s",
        "artists": {"artist": [{"id": "a"}, {"name": "no-id"}]},
    }
    debug_message.analyze_message(message, "masters", "discogs")
    assert "Artist 1 missing 'id' field" in capsys.readouterr().out


def test_analyze_masters_single_artist_missing_id(capsys) -> None:
    message = {"id": "1", "title": "t", "sha256": "s", "artists": {"artist": {"name": "solo"}}}
    debug_message.analyze_message(message, "masters", "discogs")
    assert "Single artist missing 'id' field" in capsys.readouterr().out


@pytest.mark.parametrize("mtype", ["artists", "labels", "releases", "unknown"])
def test_analyze_other_types(mtype: str, capsys) -> None:
    message = {"id": "1", "name": "n", "title": "t", "sha256": "s"}
    debug_message.analyze_message(message, mtype, "discogs")
    assert "Message Analysis" in capsys.readouterr().out


def test_analyze_truncates_large_message(capsys) -> None:
    message = {"id": "1", "sha256": "s", "blob": "x" * 5000}
    debug_message.analyze_message(message, "unknown", "discogs")
    assert "..." in capsys.readouterr().out


# --------------------------------------------------------------------------- #
# analyze_message — MusicBrainz schema regression
# --------------------------------------------------------------------------- #
def test_analyze_musicbrainz_release_uses_name_not_title(capsys) -> None:
    """A real, well-formed MusicBrainz release message (per
    extractor/src/jsonl_parser.rs::parse_mb_release_line: "name", empty-string
    "sha256", no "title") must NOT be flagged as missing "title" — that was the
    exact false positive this bead reports."""
    message = {
        "id": "mbid-1234",
        "name": "Abbey Road",
        "sha256": "",
        "disambiguation": "",
        "barcode": "0602567900828",
        "status": "Official",
    }
    debug_message.analyze_message(message, "releases", "musicbrainz")
    out = capsys.readouterr().out
    assert "✗ title: MISSING" not in out
    assert "Missing required fields" not in out
    assert "✓ name" in out


def test_analyze_musicbrainz_release_group_uses_name(capsys) -> None:
    message = {"id": "mbid-rg-1", "name": "Abbey Road", "sha256": "", "mb_type": "Album"}
    debug_message.analyze_message(message, "release-groups", "musicbrainz")
    out = capsys.readouterr().out
    assert "Missing required fields" not in out


def test_analyze_discogs_release_still_requires_title(capsys) -> None:
    """The Discogs schema must still require 'title' — this fix must not weaken
    validation for the source it was already correct for."""
    message = {"id": "1", "sha256": "s"}
    debug_message.analyze_message(message, "releases", "discogs")
    out = capsys.readouterr().out
    assert "✗ title: MISSING" in out
    assert "Missing required fields: title" in out


# --------------------------------------------------------------------------- #
# analyze_message — media block (ADR 0007)
# --------------------------------------------------------------------------- #
_WELL_FORMED_MEDIA = {
    "taxonomy_version": "1",
    "items": [
        {
            "family": "vinyl",
            "medium": "vinyl_12",
            "qty": 1,
            "size_inches": 12,
            "speed_rpm": None,
            "channels": None,
            "codec": None,
            "variants": [],
            "appearance": [],
            "position": None,
            "track_count": None,
            "source": {"provider": "discogs", "name": "Vinyl", "descriptions": ["LP", "Album"], "text": None},
        }
    ],
    "families": ["vinyl"],
    "release_kind": "album",
    "traits": [],
    "edition": [],
    "packaging": None,
    "container": None,
    "flags": [],
    "unmapped": {"formats": [], "descriptions": []},
}


def test_analyze_discogs_release_media_absent(capsys) -> None:
    message = {"id": "1", "title": "t", "sha256": "s"}
    debug_message.analyze_message(message, "releases", "discogs")
    out = capsys.readouterr().out
    assert "- media: not present" in out
    assert "No obvious issues detected" in out


def test_analyze_discogs_release_media_present_well_formed(capsys) -> None:
    message = {"id": "1", "title": "t", "sha256": "s", "media": _WELL_FORMED_MEDIA}
    debug_message.analyze_message(message, "releases", "discogs")
    out = capsys.readouterr().out
    assert "✓ media: dict" in out
    assert "No obvious issues detected" in out


def test_analyze_discogs_release_media_malformed_not_object(capsys) -> None:
    message = {"id": "1", "title": "t", "sha256": "s", "media": "not-an-object"}
    debug_message.analyze_message(message, "releases", "discogs")
    out = capsys.readouterr().out
    assert "media: expected object, got str" in out


def test_analyze_discogs_release_media_malformed_missing_lists(capsys) -> None:
    message = {"id": "1", "title": "t", "sha256": "s", "media": {"taxonomy_version": "1"}}
    debug_message.analyze_message(message, "releases", "discogs")
    out = capsys.readouterr().out
    assert "media.families: expected list" in out
    assert "media.items: expected list" in out
    assert "media.unmapped: expected object" in out


def test_analyze_musicbrainz_release_media_absent(capsys) -> None:
    message = {"id": "mbid-1", "name": "n", "sha256": ""}
    debug_message.analyze_message(message, "releases", "musicbrainz")
    out = capsys.readouterr().out
    assert "- media: not present" in out
    assert "- media_raw: not present" in out
    assert "No obvious issues detected" in out


def test_analyze_musicbrainz_release_media_present_well_formed(capsys) -> None:
    mb_media = dict(_WELL_FORMED_MEDIA)
    mb_media["release_kind"] = None
    mb_media["items"] = [
        {
            **_WELL_FORMED_MEDIA["items"][0],
            "position": 1,
            "track_count": 9,
            "source": {"provider": "musicbrainz", "name": '12" Vinyl', "descriptions": [], "text": None},
        }
    ]
    message = {
        "id": "mbid-1",
        "name": "n",
        "sha256": "",
        "media": mb_media,
        "media_raw": [{"format": '12" Vinyl', "format_id": None, "position": 1, "title": "", "track_count": 9}],
    }
    debug_message.analyze_message(message, "releases", "musicbrainz")
    out = capsys.readouterr().out
    assert "✓ media: dict" in out
    assert "✓ media_raw: list" in out
    assert "No obvious issues detected" in out


def test_analyze_discogs_release_media_malformed_taxonomy_version(capsys) -> None:
    media = dict(_WELL_FORMED_MEDIA)
    media["taxonomy_version"] = 1  # must be a string per ADR 0007
    message = {"id": "1", "title": "t", "sha256": "s", "media": media}
    debug_message.analyze_message(message, "releases", "discogs")
    out = capsys.readouterr().out
    assert "media.taxonomy_version: expected string" in out


def test_analyze_discogs_release_media_malformed_unmapped_descriptions(capsys) -> None:
    media = dict(_WELL_FORMED_MEDIA)
    media["unmapped"] = {"formats": [], "descriptions": "oops"}
    message = {"id": "1", "title": "t", "sha256": "s", "media": media}
    debug_message.analyze_message(message, "releases", "discogs")
    out = capsys.readouterr().out
    assert "media.unmapped.descriptions: expected list" in out


def test_analyze_musicbrainz_release_media_malformed_unmapped_lists(capsys) -> None:
    message = {
        "id": "mbid-1",
        "name": "n",
        "sha256": "",
        "media": {
            "taxonomy_version": "1",
            "items": [],
            "families": [],
            "unmapped": {"formats": "oops", "descriptions": []},
        },
    }
    debug_message.analyze_message(message, "releases", "musicbrainz")
    out = capsys.readouterr().out
    assert "media.unmapped.formats: expected list" in out


def test_analyze_musicbrainz_release_media_raw_malformed(capsys) -> None:
    message = {"id": "mbid-1", "name": "n", "sha256": "", "media_raw": "oops"}
    debug_message.analyze_message(message, "releases", "musicbrainz")
    out = capsys.readouterr().out
    assert "media_raw: expected list, got str" in out


def test_analyze_musicbrainz_release_media_raw_entry_malformed(capsys) -> None:
    message = {"id": "mbid-1", "name": "n", "sha256": "", "media_raw": [{"format": "CD"}, "not-an-object"]}
    debug_message.analyze_message(message, "releases", "musicbrainz")
    out = capsys.readouterr().out
    assert "media_raw[1]: expected object, got str" in out


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def test_main_no_args_exits(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(debug_message.sys, "argv", ["debug_message.py"])
    with pytest.raises(SystemExit) as exc:
        debug_message.main()
    assert exc.value.code == 2
    assert "usage: groovemap-debug-message" in capsys.readouterr().err


def test_main_invalid_queue_type(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(debug_message.sys, "argv", ["debug_message.py", "bogus"])
    with pytest.raises(SystemExit) as exc:
        debug_message.main()
    assert exc.value.code == 2
    assert "invalid queue type" in capsys.readouterr().err


def test_main_invalid_consumer(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(debug_message.sys, "argv", ["debug_message.py", "artists", "bogus"])
    with pytest.raises(SystemExit) as exc:
        debug_message.main()
    assert exc.value.code == 2
    assert "invalid choice: 'bogus'" in capsys.readouterr().err


def test_main_happy_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(debug_message.sys, "argv", ["debug_message.py", "artists", "tableinator"])
    with (
        patch.object(debug_message, "get_message_from_queue", return_value={"id": "1"}) as getter,
        patch.object(debug_message, "analyze_message") as analyzer,
    ):
        debug_message.main()

    getter.assert_called_once()
    # Queue name is composed from the tableinator prefix + type.
    assert getter.call_args.args[0].endswith("-artists")
    analyzer.assert_called_once_with({"id": "1"}, "artists", "discogs")


def test_main_musicbrainz_consumer_passes_musicbrainz_source(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(debug_message.sys, "argv", ["debug_message.py", "release-groups", "brainzgraphinator"])
    with (
        patch.object(debug_message, "get_message_from_queue", return_value={"id": "1"}) as getter,
        patch.object(debug_message, "analyze_message") as analyzer,
    ):
        debug_message.main()

    getter.assert_called_once()
    assert getter.call_args.args[0].endswith("-release-groups")
    analyzer.assert_called_once_with({"id": "1"}, "release-groups", "musicbrainz")


# --------------------------------------------------------------------------- #
# main — cross-source (consumer, queue_type) rejection
# --------------------------------------------------------------------------- #
def test_main_rejects_discogs_only_type_for_brainz_consumer(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """ "masters" only exists on the Discogs side — no MusicBrainz consumer ever
    declares a masters queue, so this combination must be rejected up front
    instead of building a queue name that doesn't exist."""
    monkeypatch.setattr(debug_message.sys, "argv", ["debug_message.py", "masters", "brainzgraphinator"])
    with pytest.raises(SystemExit) as exc:
        debug_message.main()
    assert exc.value.code == 2
    out = capsys.readouterr().err
    assert "invalid queue type" in out
    assert "brainzgraphinator" in out


def test_main_rejects_musicbrainz_only_type_for_discogs_consumer(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """ "release-groups" only exists on the MusicBrainz side — graphinator/
    tableinator never declare a release-groups queue."""
    monkeypatch.setattr(debug_message.sys, "argv", ["debug_message.py", "release-groups", "graphinator"])
    with pytest.raises(SystemExit) as exc:
        debug_message.main()
    assert exc.value.code == 2
    out = capsys.readouterr().err
    assert "invalid queue type" in out
    assert "graphinator" in out


@pytest.mark.parametrize("error", [_REFUSED, _LOGIN_REFUSED, _NO_QUEUE])
def test_main_reports_a_broker_failure_and_exits_one(
    error: Exception,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The evidence: each of these printed "No message available in queue" and exited 0."""
    monkeypatch.setattr(debug_message.sys, "argv", ["debug_message.py", "releases"])
    with patch.object(debug_message.pika, "BlockingConnection", side_effect=error), pytest.raises(SystemExit) as exc:
        debug_message.main()
    assert exc.value.code == 1
    captured = capsys.readouterr()
    assert "No message available" not in captured.out
    assert "Message Analysis" not in captured.out
    assert captured.err.startswith(f"Error: could not peek at {debug_message.AMQP_QUEUE_PREFIX_GRAPHINATOR}-releases: {type(error).__name__}: ")
    assert captured.err.strip() != f"Error: could not peek at {debug_message.AMQP_QUEUE_PREFIX_GRAPHINATOR}-releases: {type(error).__name__}:"


def test_main_empty_queue_is_reported_and_exits_zero(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(debug_message.sys, "argv", ["debug_message.py", "releases"])
    with patch.object(debug_message.pika, "BlockingConnection", return_value=_fake_connection(None)):
        debug_message.main()
    captured = capsys.readouterr()
    assert "No message available in queue" in captured.out
    assert captured.err == ""


def test_get_message_names_an_unreadable_password_file(monkeypatch: pytest.MonkeyPatch) -> None:
    """An unreadable RABBITMQ_PASSWORD_FILE is a MessagePeekError, not a traceback."""
    monkeypatch.delenv("RABBITMQ_PASSWORD", raising=False)
    monkeypatch.setenv("RABBITMQ_PASSWORD_FILE", "/run/secrets/example-rabbitmq-password")
    with pytest.raises(debug_message.MessagePeekError, match="Cannot read secret file for RABBITMQ_PASSWORD"):
        debug_message.get_message_from_queue("q")


def test_main_exits_one_line_on_an_unreadable_password_file(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("RABBITMQ_PASSWORD_FILE", "/run/secrets/example-rabbitmq-password")
    monkeypatch.setattr("sys.argv", ["debug-message", "releases", "graphinator"])
    with pytest.raises(SystemExit) as exit_info:
        debug_message.main()
    assert exit_info.value.code == 1
    err = capsys.readouterr().err
    assert "Cannot read secret file for RABBITMQ_PASSWORD" in err
    assert "Traceback" not in err
