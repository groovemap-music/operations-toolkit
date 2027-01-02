"""Queue counts, rates, and consumer connections without management statistics.

Counts and counters come from the rabbitmq_prometheus ``/metrics/detailed`` endpoint
(ADR 0017). Consumer connection names are not exposed there, and the management API
returns neither them nor ``message_stats`` once metrics collection is disabled, so they are
joined from ``rabbitmqctl`` inside the broker container (exercised against a real broker by ``just test-integration``).
"""

from __future__ import annotations

import json
import math
import os
import re
import subprocess  # nosec B404
from typing import Any
from urllib.parse import urlsplit

import requests

from groovemap_operations._deployment import DEFAULT_RABBITMQ_CONTAINER, ConfigurationError, rabbitmq_container
from groovemap_operations._transport import docker_exec_output, rabbitmq_detailed_metrics
from groovemap_operations.catalog_contract import DISCOGS_EXCHANGE_PREFIX, MUSICBRAINZ_EXCHANGE_PREFIX
from groovemap_operations.secrets import redact_secrets


DEFAULT_PROMETHEUS_URL = "http://localhost:15692"
DEFAULT_CONTAINER = DEFAULT_RABBITMQ_CONTAINER
DEFAULT_SAMPLE_INTERVAL = 5.0
# Below a second the two samples are too close for a meaningful rate; above an hour the check
# is no longer a check.
MIN_SAMPLE_INTERVAL = 1.0
MAX_SAMPLE_INTERVAL = 3600.0

_GAUGES = {
    "rabbitmq_detailed_queue_messages": "messages",
    "rabbitmq_detailed_queue_messages_ready": "messages_ready",
    "rabbitmq_detailed_queue_messages_unacked": "messages_unacknowledged",
    "rabbitmq_detailed_queue_consumers": "consumers",
    "rabbitmq_detailed_queue_messages_acked_total": "acked_total",
    "rabbitmq_detailed_queue_exchange_messages_published_total": "published_total",
}
_SAMPLE_LINE = re.compile(r"^([A-Za-z_:][A-Za-z0-9_:]*)\{(.*)\}\s+(\S+)\s*$")
_LABEL = re.compile(r'(\w+)="((?:[^"\\]|\\.)*)"')


def prometheus_url() -> str:
    """Return the rabbitmq_prometheus base URL (no credentials are needed or sent)."""
    return os.environ.get("RABBITMQ_PROMETHEUS_URL", DEFAULT_PROMETHEUS_URL).rstrip("/")


def broker_container() -> str:
    """Return the broker container used for the consumer-connection lookup.

    Raises ``ConfigurationError`` when ``RABBITMQ_CONTAINER`` is not a usable Docker name, so an
    option-like value is refused here rather than handed to ``docker exec``.
    """
    return rabbitmq_container()


def sample_interval() -> float:
    """Return the seconds between the two samples used for rates, from ``RABBITMQ_SAMPLE_INTERVAL``.

    Unset or blank means the default. Anything else must be a number of seconds from
    ``MIN_SAMPLE_INTERVAL`` to ``MAX_SAMPLE_INTERVAL``; a value outside that range, or one that is
    not a number, raises ``ConfigurationError`` rather than quietly sampling at the default, so a
    typo in the setting is reported instead of hidden.
    """
    text = os.environ.get("RABBITMQ_SAMPLE_INTERVAL", "").strip()
    if not text:
        return DEFAULT_SAMPLE_INTERVAL
    try:
        value = float(text)
    except ValueError:
        value = math.nan
    # NaN fails both comparisons, so "nan" is rejected along with "inf" and out-of-range numbers.
    if not MIN_SAMPLE_INTERVAL <= value <= MAX_SAMPLE_INTERVAL:
        raise ConfigurationError(
            f"RABBITMQ_SAMPLE_INTERVAL must be a number of seconds from {MIN_SAMPLE_INTERVAL:g} to {MAX_SAMPLE_INTERVAL:g}, not {text!r}"
        )
    return value


def queue_pattern() -> str:
    """Build the queue regex from the contract prefixes, honoring environment overrides."""
    prefixes = "|".join(re.escape(prefix) for prefix in (DISCOGS_EXCHANGE_PREFIX, MUSICBRAINZ_EXCHANGE_PREFIX))
    return f"^(?:{prefixes})-"


INVALID_ENDPOINT = "<unparseable URL>"


def display_endpoint(url: str) -> str:
    """Return scheme://host[:port] only, so a URL that embeds credentials is never printed.

    A URL with no parseable host (no ``scheme://``, a non-numeric port, a broken IPv6
    literal) returns ``INVALID_ENDPOINT`` rather than any part of the input, and this never
    raises: it runs inside error handlers, where an exception would surface the original
    request error and the full URL with it.
    """
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return INVALID_ENDPOINT
    if not parts.scheme or not parts.hostname:
        return INVALID_ENDPOINT
    suffix = f":{port}" if port else ""
    return f"{parts.scheme}://{parts.hostname}{suffix}"


def redact_url_credentials(text: str, url: str) -> str:
    """Remove the userinfo (``user:password@``) of ``url`` and its password from ``text``.

    For messages that may echo a request URL, such as an unexpected exception's text.
    """
    try:
        parts = urlsplit(url)
        password = parts.password
    except ValueError:
        # An unparseable URL: drop it entirely rather than guess where its secret is.
        return text.replace(url, INVALID_ENDPOINT) if url else text
    userinfo, at, _host = parts.netloc.rpartition("@")
    if at and userinfo:
        text = text.replace(f"{userinfo}@", "")
    if password:
        text = text.replace(password, "***")
    return text


def describe_request_error(error: requests.RequestException, base_url: str) -> str:
    """Describe a failed metrics request by status or error type, never by its text.

    requests puts the full URL, credentials included, in its exception messages.
    """
    endpoint = display_endpoint(base_url)
    if isinstance(error, requests.HTTPError):
        status = error.response.status_code if error.response is not None else "unknown"
        return f"HTTP {status} from {endpoint}"
    if isinstance(error, NotMetricsError):
        return f"HTTP 200 from {endpoint}, but the body is not Prometheus metrics (a proxy sign-in page or the wrong port?)"
    if isinstance(error, requests.ConnectionError):
        return f"could not connect to {endpoint} ({type(error).__name__})"
    return f"request to {endpoint} failed ({type(error).__name__})"


def parse_detailed_metrics(text: str) -> list[dict[str, Any]]:
    """Parse /metrics/detailed exposition text into one dict per queue, sorted by name.

    Keys mirror the management payload (``name``, ``messages``, ``messages_ready``,
    ``messages_unacknowledged``, ``consumers``) plus ``vhost`` and the cumulative
    ``acked_total`` / ``published_total`` counters. A series the broker has not emitted yet
    (a counter appears with the first publish or ack) is reported as 0. ``published_total``
    sums the per-exchange series of a queue.
    """
    queues: dict[tuple[str, str], dict[str, Any]] = {}
    for line in text.splitlines():
        match = _SAMPLE_LINE.match(line)
        if match is None or match.group(1) not in _GAUGES:
            continue
        labels = dict(_LABEL.findall(match.group(2)))
        if "queue" not in labels:
            continue
        key = (labels.get("vhost", ""), labels["queue"])
        queue = queues.setdefault(
            key,
            {
                "name": key[1],
                "vhost": key[0],
                "messages": 0,
                "messages_ready": 0,
                "messages_unacknowledged": 0,
                "consumers": 0,
                "acked_total": 0,
                "published_total": 0,
            },
        )
        field = _GAUGES[match.group(1)]
        value = int(float(match.group(3)))
        # The published counter has one series per publishing exchange (a retry or DLX
        # republish through the default exchange adds a second one), so it is summed.
        queue[field] = queue[field] + value if field == "published_total" else value
    return sorted(queues.values(), key=lambda q: (q["name"], q["vhost"]))


class NotMetricsError(requests.RequestException):
    """The endpoint answered 200 with a body that is not Prometheus exposition text."""

    def __init__(self) -> None:
        super().__init__("response is not Prometheus metrics")


_EXPOSITION = re.compile(r"^(?:# TYPE |rabbitmq_)", re.MULTILINE)


def fetch_queue_metrics(
    base_url: str | None = None,
    *,
    request_get: Any = requests.get,
) -> list[dict[str, Any]]:
    """Fetch and parse the current per-queue metrics; raises requests exceptions on failure."""
    text = rabbitmq_detailed_metrics(request_get, base_url or prometheus_url(), queue_pattern())
    # A broker with no queues still prints the `# TYPE` headers of the families; an HTML sign-in
    # page from a proxy, an empty body or JSON from the wrong port has neither.
    if _EXPOSITION.search(text) is None:
        raise NotMetricsError
    return parse_detailed_metrics(text)


def counter_rate(previous: int, current: int, seconds: float) -> float | None:
    """Return messages/second between two counter samples, or None when it cannot be known.

    A decrease means the broker restarted or the queue was recreated between samples, so
    the interval has no meaningful rate.
    """
    if seconds <= 0 or current < previous:
        return None
    return (current - previous) / seconds


def queue_rates(
    previous: list[dict[str, Any]],
    current: list[dict[str, Any]],
    seconds: float,
) -> dict[tuple[str, str], dict[str, float | None]]:
    """Compute publish and ack rates for queues present in both samples."""
    before = {(q["vhost"], q["name"]): q for q in previous}
    rates: dict[tuple[str, str], dict[str, float | None]] = {}
    for queue in current:
        key = (queue["vhost"], queue["name"])
        if key not in before:
            continue
        rates[key] = {
            "publish": counter_rate(before[key]["published_total"], queue["published_total"], seconds),
            "ack": counter_rate(before[key]["acked_total"], queue["acked_total"], seconds),
        }
    return rates


class ConsumerLookupError(Exception):
    """The consumer lookup through ``docker exec rabbitmqctl`` failed; the message says why."""


def _failure_reason(error: Exception) -> str:
    if isinstance(error, subprocess.CalledProcessError):
        stderr = error.stderr if isinstance(error.stderr, str) else ""
        lines = [line.strip() for line in stderr.splitlines() if line.strip()]
        return redact_secrets(lines[0])[:200] if lines else f"docker exec exited with status {error.returncode}"
    if isinstance(error, subprocess.TimeoutExpired):
        return "docker exec timed out"
    if isinstance(error, OSError):
        return redact_secrets(str(error))[:200]
    return "rabbitmqctl returned unexpected output"


def _client_set_name(properties: Any) -> str:
    """Read ``connection_name`` from a connection's ``client_properties`` (rows of key, type, value)."""
    for entry in properties or []:
        if isinstance(entry, list) and len(entry) == 3 and entry[0] == "connection_name":
            return str(entry[2]).strip()
    return ""


def consumer_connections(
    container: str | None = None,
    *,
    run: Any = subprocess.run,
) -> dict[str, list[dict[str, str]]]:
    """Map queue name to its consumers' tags and connection names.

    Joins ``list_consumers`` (queue, channel pid, tag) with ``list_channels`` (channel pid,
    connection pid) and ``list_connections`` (connection pid, address ``name``,
    ``client_properties``). All three read broker state directly and need no credentials.
    A connection's ``connection_name`` is the ``connection_name`` its client set in
    ``client_properties`` (RabbitMQ 4.4.0 has no ``user_provided_name`` column), or the address
    pair only when the client set none. Raises ``ConsumerLookupError`` with the first line of
    rabbitmqctl's error when the lookup fails.
    """
    container = container or broker_container()
    try:
        consumers = _ctl_json(run, container, "list_consumers", "queue_name", "channel_pid", "consumer_tag")
        channels = _ctl_json(run, container, "list_channels", "pid", "connection")
        connections = _ctl_json(run, container, "list_connections", "pid", "name", "client_properties")
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError, ValueError, KeyError, TypeError) as error:
        raise ConsumerLookupError(_failure_reason(error)) from error
    connection_of_channel = {row["pid"]: row["connection"] for row in channels}
    name_of_connection = {row["pid"]: _client_set_name(row.get("client_properties")) or row["name"] for row in connections}
    result: dict[str, list[dict[str, str]]] = {}
    for row in consumers:
        connection = connection_of_channel.get(row["channel_pid"], "")
        result.setdefault(row["queue_name"], []).append(
            {"consumer_tag": row["consumer_tag"], "connection_name": name_of_connection.get(connection, "Unknown")},
        )
    return result


def _ctl_json(run: Any, container: str, command: str, *columns: str) -> list[dict[str, Any]]:
    output = docker_exec_output(run, container, "rabbitmqctl", "--quiet", "--formatter", "json", command, *columns)
    rows: list[dict[str, Any]] = json.loads(output)
    return rows
