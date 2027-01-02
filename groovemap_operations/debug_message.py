#!/usr/bin/env python3

import json
import os
import ssl
import sys
from typing import Any, cast

import pika

from groovemap_operations._cli import build_parser, interruptible
from groovemap_operations._deployment import AmqpEndpoint, ConfigurationError, amqp_endpoint
from groovemap_operations._terminal import mark
from groovemap_operations._transport import describe_error
from groovemap_operations.catalog_contract import (
    AMQP_QUEUE_PREFIX_BRAINZGRAPHINATOR,
    AMQP_QUEUE_PREFIX_BRAINZTABLEINATOR,
    AMQP_QUEUE_PREFIX_GRAPHINATOR,
    AMQP_QUEUE_PREFIX_TABLEINATOR,
)
from groovemap_operations.secrets import get_secret


def _ssl_options(endpoint: AmqpEndpoint) -> pika.SSLOptions | None:
    """TLS options for the peek: the certificate chain and the host name are always checked.

    Trust is the system store, or the file in ``RABBITMQ_TLS_CA_FILE`` for a private CA.
    """
    if not endpoint.tls:
        return None
    context = ssl.create_default_context(cafile=endpoint.ca_file)
    return pika.SSLOptions(context, server_hostname=endpoint.host)


def _peek_message_body(
    queue_name: str,
    endpoint: AmqpEndpoint,
    username: str,
    password: str,
) -> bytes | None:
    """Fetch one body and requeue its delivery before returning it."""
    connection = None
    try:
        credentials = pika.PlainCredentials(username, password)
        connection = pika.BlockingConnection(
            pika.ConnectionParameters(
                host=endpoint.host,
                port=endpoint.port,
                virtual_host=endpoint.virtual_host,
                credentials=credentials,
                ssl_options=_ssl_options(endpoint),
                socket_timeout=10,
                blocked_connection_timeout=30,
            )
        )
        channel = connection.channel()

        method, _properties, body = channel.basic_get(queue=queue_name, auto_ack=False)
        if not method:
            return None
        delivery_tag = method.delivery_tag
        if delivery_tag is None:
            # Leave the invalid delivery unacknowledged; closing the connection requeues it.
            raise ValueError("RabbitMQ delivery is missing a delivery tag")
        # Requeue before interpretation so malformed JSON cannot strand a delivery.
        channel.basic_nack(delivery_tag=delivery_tag, requeue=True)
        return cast("bytes", body)
    finally:
        if connection and not connection.is_closed:
            connection.close()


class MessagePeekError(Exception):
    """The queue could not be read, or its message could not be decoded; the text is the cause."""


def broker_endpoint(host: str | None = None, port: int | None = None, virtual_host: str | None = None) -> AmqpEndpoint:
    """Return the AMQP endpoint to peek through: each argument given, else ``RABBITMQ_HOST``/``PORT``/``VHOST``.

    Also applies ``RABBITMQ_TLS``, ``RABBITMQ_TLS_CA_FILE`` and ``RABBITMQ_ALLOW_PLAINTEXT``.
    Raises MessagePeekError when a variable that is needed holds an unusable value, or when the
    login would cross a network unencrypted.
    """
    try:
        return amqp_endpoint(host, port, virtual_host)
    except ConfigurationError as e:
        raise MessagePeekError(str(e)) from e


def get_message_from_queue(
    queue_name: str,
    host: str | None = None,
    username: str | None = None,
    password: str | None = None,
    port: int | None = None,
    virtual_host: str | None = None,
) -> dict[str, Any] | None:
    """Peek at a message from the queue without consuming it.

    The broker is ``host``/``port``/``virtual_host`` where given, and otherwise
    ``RABBITMQ_HOST``/``RABBITMQ_PORT``/``RABBITMQ_VHOST`` (default ``localhost:5672``, vhost ``/``).
    Off this machine the connection uses TLS with the certificate and host name checked (see ``broker_endpoint``).
    Returns None only when the queue is empty. Raises MessagePeekError when the broker
    cannot be reached, refuses the login or the queue, or the body is not a JSON object,
    so a failure is never reported as an empty queue.
    """
    endpoint = broker_endpoint(host, port, virtual_host)
    username = username or os.environ.get("RABBITMQ_USERNAME", "groovemap")
    try:
        password = password or get_secret("RABBITMQ_PASSWORD", "")
    except ValueError as e:  # an unreadable RABBITMQ_PASSWORD_FILE
        raise MessagePeekError(str(e)) from e
    try:
        body = _peek_message_body(queue_name, endpoint, username, password)
    except Exception as e:
        raise MessagePeekError(describe_error(e, redact=[password])) from e
    if body is None:
        return None
    try:
        message = json.loads(body)
    except ValueError as e:  # JSONDecodeError and UnicodeDecodeError
        raise MessagePeekError(f"message body is not JSON ({describe_error(e)})") from e
    if not isinstance(message, dict):
        raise MessagePeekError(f"message body is a JSON {type(message).__name__}, not an object")
    return message


# Field specs are keyed on (source, message_type) because the type names
# "artists"/"labels"/"releases" are shared between Discogs and MusicBrainz, but
# the wire schemas differ. Discogs messages carry "title" for masters/releases;
# MusicBrainz messages carry "name" for every type (parse_mb_release_line emits
# "name": v["title"]) and always set "sha256" to the empty string rather than
# omitting it. Keep these distinctions covered as a wire-shape regression.
#
# "media" is the additive canonical media block both producers attach to
# "releases" events (ADR 0007: /design/docs/adr/0007-canonical-media-taxonomy.md,
# shape: /design/taxonomy/media/v1/media-block.schema.json). MusicBrainz also
# carries "media_raw", the raw {format, format_id, position, title, track_count}
# medium list its producer keeps alongside the mapped block.
_DISCOGS_FIELD_SPECS: dict[str, tuple[list[str], list[str]]] = {
    "masters": (["id", "title", "sha256"], ["artists", "genres", "styles", "year"]),
    "artists": (["id", "name", "sha256"], ["members", "groups", "aliases"]),
    "labels": (["id", "name", "sha256"], ["parentLabel", "sublabels"]),
    "releases": (["id", "title", "sha256"], ["artists", "labels", "master_id", "genres", "styles", "media"]),
}

_MUSICBRAINZ_FIELD_SPECS: dict[str, tuple[list[str], list[str]]] = {
    "artists": (["id", "name", "sha256"], ["disambiguation", "external_links"]),
    "labels": (["id", "name", "sha256"], ["disambiguation", "external_links"]),
    "releases": (
        ["id", "name", "sha256"],
        ["disambiguation", "barcode", "status", "release_group_mbid", "external_links", "media", "media_raw"],
    ),
    "release-groups": (["id", "name", "sha256"], ["mb_type", "secondary_types", "first_release_date", "disambiguation", "external_links"]),
}


def _shorten(text: str, limit: int) -> str:
    """Return ``text``, cut to ``limit`` characters with ``...`` only when something was cut."""
    return text[:limit] + "..." if len(text) > limit else text


def _media_shape_issues(media: Any) -> list[str]:
    """Return a description of every way an optional `media` block deviates from
    the ADR 0007 canonical shape.

    This is a lightweight operator-triage check, not full JSON Schema
    validation against media-block.schema.json — it confirms the block is an
    object carrying a `families` list, an `items` list, a string
    `taxonomy_version`, and an `unmapped` object with `formats`/`descriptions`
    lists, so a malformed block is obvious at a glance instead of silently
    printing as "media: dict with N keys"."""
    if not isinstance(media, dict):
        return [f"media: expected object, got {type(media).__name__}"]

    issues: list[str] = []
    if not isinstance(media.get("families"), list):
        issues.append("media.families: expected list")
    if not isinstance(media.get("items"), list):
        issues.append("media.items: expected list")
    if not isinstance(media.get("taxonomy_version"), str):
        issues.append("media.taxonomy_version: expected string")

    unmapped = media.get("unmapped")
    if not isinstance(unmapped, dict):
        issues.append("media.unmapped: expected object")
    else:
        if not isinstance(unmapped.get("formats"), list):
            issues.append("media.unmapped.formats: expected list")
        if not isinstance(unmapped.get("descriptions"), list):
            issues.append("media.unmapped.descriptions: expected list")

    return issues


def _media_raw_shape_issues(media_raw: Any) -> list[str]:
    """Return a description of every way an optional MusicBrainz `media_raw`
    list deviates from its {format, format_id, position, title, track_count}
    per-medium shape (a plain list of objects — the raw pre-taxonomy medium
    entries the MusicBrainz producer keeps alongside the mapped `media` block)."""
    if not isinstance(media_raw, list):
        return [f"media_raw: expected list, got {type(media_raw).__name__}"]
    return [f"media_raw[{i}]: expected object, got {type(entry).__name__}" for i, entry in enumerate(media_raw) if not isinstance(entry, dict)]


def analyze_message(message: dict[str, Any] | None, message_type: str, source: str) -> None:
    """Analyze a message for potential issues.

    ``source`` is "discogs" or "musicbrainz" and selects the correct field
    schema for ``message_type`` — the two sources share type names but not
    wire shapes. The source/entity distinction is part of the promoted contract.
    """
    print(f"\n{mark('📋')}Message Analysis for {message_type} ({source})")
    print("=" * 60)

    if not message:
        print("No message available in queue")
        return

    print(f"Message ID: {message.get('id', 'MISSING')}")
    print(f"SHA256: {_shorten(str(message.get('sha256', 'MISSING')), 16)}")

    field_specs = _MUSICBRAINZ_FIELD_SPECS if source == "musicbrainz" else _DISCOGS_FIELD_SPECS
    required_fields, optional_fields = field_specs.get(message_type, (["id", "sha256"], []))

    print(f"\n{mark('✅')}Required Fields:")
    missing_required = []
    for field in required_fields:
        if field in message:
            print(f"  ✓ {field}: {_shorten(str(message[field]), 50)}")
        else:
            missing_required.append(field)
            print(f"  ✗ {field}: MISSING")

    print(f"\n{mark('📌')}Optional Fields:")
    for field in optional_fields:
        if field in message:
            value = message[field]
            if isinstance(value, dict):
                print(f"  ✓ {field}: {type(value).__name__} with {len(value)} keys")
            elif isinstance(value, list):
                print(f"  ✓ {field}: {type(value).__name__} with {len(value)} items")
            else:
                print(f"  ✓ {field}: {_shorten(str(value), 50)}")
        else:
            print(f"  - {field}: not present")

    print(f"\n{mark('⚠️')}Potential Issues:")
    issues = []

    if missing_required:
        issues.append(f"Missing required fields: {', '.join(missing_required)}")

    if message_type == "masters" and "artists" in message:
        artists = message["artists"]
        if isinstance(artists, dict) and "artist" in artists:
            artist_list = artists["artist"]
            if isinstance(artist_list, list):
                for i, artist in enumerate(artist_list[:3]):  # Validate only the first three artists.
                    if not isinstance(artist, dict) or "id" not in artist:
                        issues.append(f"Artist {i} missing 'id' field")
            elif isinstance(artist_list, dict) and "id" not in artist_list:
                issues.append("Single artist missing 'id' field")

    if "media" in message:
        issues.extend(_media_shape_issues(message["media"]))

    if "media_raw" in message:
        issues.extend(_media_raw_shape_issues(message["media_raw"]))

    if issues:
        for issue in issues:
            print(f"  • {issue}")
    else:
        print("  No obvious issues detected")

    print(f"\n{mark('📄')}Full Message Structure:")
    formatted = json.dumps(message, indent=2)
    print(formatted[:1000] + "..." if len(formatted) > 1000 else formatted)


_CONSUMER_PREFIXES = {
    "graphinator": AMQP_QUEUE_PREFIX_GRAPHINATOR,
    "tableinator": AMQP_QUEUE_PREFIX_TABLEINATOR,
    "brainzgraphinator": AMQP_QUEUE_PREFIX_BRAINZGRAPHINATOR,
    "brainztableinator": AMQP_QUEUE_PREFIX_BRAINZTABLEINATOR,
}

_DISCOGS_TYPES = ["artists", "labels", "masters", "releases"]
_MUSICBRAINZ_TYPES = ["artists", "labels", "release-groups", "releases"]

# Consumers that read from the MusicBrainz fanout exchanges — every other
# consumer (graphinator/tableinator) reads from the Discogs exchanges. Used to
# pick the correct queue-type set AND field schema for a given consumer
# by the promoted producer contract.
_BRAINZ_CONSUMERS = {"brainzgraphinator", "brainztableinator"}


# The same sentence leads the Justfile comment, the README and the reference (tests/test_peek_labelling.py).
PEEK_STATE = "Changes state: gets and requeues one message, which can change delivery order."
PEEK_SUMMARY = f"{PEEK_STATE} Avoid on production queues. It then checks the message's shape."
PEEK_EPILOG = (
    "Configuration: see docs/configuration.md (RABBITMQ_HOST, RABBITMQ_PORT, RABBITMQ_VHOST, RABBITMQ_USERNAME, "
    "RABBITMQ_PASSWORD_FILE, RABBITMQ_TLS, RABBITMQ_TLS_CA_FILE). Off this machine the login is sent over TLS."
)


@interruptible
def main() -> None:
    parser = build_parser("groovemap-debug-message", PEEK_SUMMARY, epilog=PEEK_EPILOG)
    parser.add_argument("queue_type", help=f"Discogs: {', '.join(_DISCOGS_TYPES)}; MusicBrainz: {', '.join(_MUSICBRAINZ_TYPES)}")
    parser.add_argument(
        "consumer", nargs="?", default="graphinator", choices=list(_CONSUMER_PREFIXES), help="consumer whose queue to read (default: graphinator)"
    )
    args = parser.parse_args()
    queue_type, consumer = args.queue_type, args.consumer

    source = "musicbrainz" if consumer in _BRAINZ_CONSUMERS else "discogs"
    valid_types = _MUSICBRAINZ_TYPES if source == "musicbrainz" else _DISCOGS_TYPES

    # Validate queue_type against the types the CONSUMER actually supports, not
    # the union of both sources — e.g. "masters brainzgraphinator" or
    # "release-groups graphinator" are impossible (source, type) combinations
    # that previously passed validation and built a queue name no consumer ever
    # declares, producing a confusing broker error instead of a clear message.
    if queue_type not in valid_types:
        parser.error(f"invalid queue type {queue_type!r} for consumer {consumer!r} (source: {source}); must be one of: {', '.join(valid_types)}")

    queue_name = f"{_CONSUMER_PREFIXES[consumer]}-{queue_type}"

    try:
        endpoint = broker_endpoint()
    except MessagePeekError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(2)  # a bad setting, not a broker failure

    print(f"{mark('🔍')}Debugging Queue: {queue_name}")
    print(f"Broker: {endpoint}")

    try:
        message = get_message_from_queue(queue_name, endpoint.host, port=endpoint.port, virtual_host=endpoint.virtual_host)
    except MessagePeekError as e:
        print(f"Error: could not peek at {queue_name}: {e}", file=sys.stderr)
        sys.exit(1)
    analyze_message(message, queue_type, source)


if __name__ == "__main__":
    main()
