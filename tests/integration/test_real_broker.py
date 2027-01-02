"""Run the RabbitMQ-facing commands against a real broker (``just test-integration``).

The unit tests feed rabbitmqctl output the test author wrote. This one starts the pinned
RabbitMQ image in a throwaway container, attaches a consumer that names its connection, and
checks what ``groovemap-check-queues`` and the message peek really return. Fake credentials only.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import uuid
from typing import TYPE_CHECKING
from unittest.mock import patch

import pika
import pytest

from groovemap_operations import check_queues, debug_message, queue_metrics
from groovemap_operations.catalog_contract import AMQP_QUEUE_PREFIX_GRAPHINATOR
from tests.integration.images import image_for


if TYPE_CHECKING:
    from collections.abc import Iterator

pytestmark = pytest.mark.integration

# The image comes from tests/integration/compose.yml, which Dependabot watches; override to test another.
PINNED_IMAGE = image_for("rabbitmq")
IMAGE = os.environ.get("GROOVEMAP_RABBITMQ_TEST_IMAGE", PINNED_IMAGE)
FAKE_USER = "fake-integration-user"
FAKE_PASSWORD = "fake-integration-password-not-real"  # nosec B105
CONNECTION_NAME = "fake-integration-consumer"
QUEUE = f"{AMQP_QUEUE_PREFIX_GRAPHINATOR}-artists"
UNNAMED_QUEUE = f"{AMQP_QUEUE_PREFIX_GRAPHINATOR}-releases"  # consumed by a connection that sets no name
PEEK_QUEUE = f"{AMQP_QUEUE_PREFIX_GRAPHINATOR}-labels"  # has a message and no consumer
PULL_TIMEOUT_SECONDS = 900
# Settings copied by hand from the deployment's rabbitmq service (deployment/docker-compose.yml), because
# nothing in this repository can read that file from CI: the two -rabbitmq_* options below and the
# `rabbitmq_prometheus` plugin. RABBITMQ_DEFAULT_QUEUE_TYPE is set too but has no effect on 4.4.0, so the
# queues that need a type declare it themselves. docs/integration-tests.md lists these.
DEPLOYMENT_ERL_ARGS = "-rabbitmq_management_agent disable_metrics_collector true -rabbitmq_prometheus return_per_object_metrics true"


def _docker(*arguments: str, check: bool = True, timeout: int = 120) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *arguments], capture_output=True, text=True, check=check, timeout=timeout)  # noqa: S603, S607  # nosec B603 B607


def _host_port(container: str, private: str) -> int:
    return int(_docker("port", container, private).stdout.splitlines()[0].rsplit(":", 1)[1])


def _ensure_image() -> None:
    """Pull the image in its own step, only when it is absent, with a limit that fits a slow pull."""
    if _docker("image", "inspect", IMAGE, check=False).returncode == 0:
        return
    try:
        pulled = _docker("pull", "--quiet", IMAGE, check=False, timeout=PULL_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        pytest.fail(f"could not pull {IMAGE}: no answer within {PULL_TIMEOUT_SECONDS} s")
    if pulled.returncode != 0:
        first_line = (pulled.stderr.strip().splitlines() or ["no error text"])[0]
        pytest.fail(f"could not pull {IMAGE}: {first_line}")


@pytest.fixture(scope="module")
def broker(request: pytest.FixtureRequest) -> Iterator[dict[str, str | int]]:
    _ensure_image()
    name = f"groovemap-ops-it-{uuid.uuid4().hex[:8]}"
    # Own container, own ephemeral host ports, no named volume, run with the deployment's queue
    # type and metrics settings. `--user rabbitmq` keeps the Erlang cookie readable on images whose
    # entrypoint does not drop root.
    _docker(
        "run", "-d", "--pull", "never", "--name", name, "--user", "rabbitmq",
        "-e", f"RABBITMQ_DEFAULT_USER={FAKE_USER}", "-e", f"RABBITMQ_DEFAULT_PASS={FAKE_PASSWORD}",
        "-e", "RABBITMQ_DEFAULT_QUEUE_TYPE=quorum", "-e", "RABBITMQ_DEFAULT_VHOST=/",
        "-e", f"RABBITMQ_SERVER_ADDITIONAL_ERL_ARGS={DEPLOYMENT_ERL_ARGS}",
        "-p", "127.0.0.1::5672", "-p", "127.0.0.1::15692", IMAGE,
    )  # fmt: skip
    try:
        for _ in range(60):
            if _docker("exec", name, "rabbitmq-diagnostics", "-q", "check_running", check=False).returncode == 0:
                break
            time.sleep(2)
        else:
            pytest.fail("the RabbitMQ container did not become ready")
        _docker("exec", name, "rabbitmq-plugins", "enable", "rabbitmq_prometheus")
        version = _docker("exec", name, "rabbitmqctl", "--quiet", "version").stdout.strip()
        reporter = request.config.pluginmanager.get_plugin("terminalreporter")
        if reporter is not None:
            reporter.write_line(f"integration broker: RabbitMQ {version} from {IMAGE}")
        assert re.fullmatch(r"\d+\.\d+\.\d+", version), version
        yield {"name": name, "amqp": _host_port(name, "5672"), "metrics": _host_port(name, "15692"), "version": version}
    finally:
        _docker("rm", "-f", "-v", name, check=False)


def _parameters(broker: dict[str, str | int], client_properties: dict[str, str] | None = None) -> pika.ConnectionParameters:
    return pika.ConnectionParameters(
        "127.0.0.1",
        int(broker["amqp"]),
        credentials=pika.PlainCredentials(FAKE_USER, FAKE_PASSWORD),
        client_properties=client_properties,
    )


@pytest.fixture(scope="module")
def consumer(broker: dict[str, str | int]) -> Iterator[None]:
    named = pika.BlockingConnection(_parameters(broker, {"connection_name": CONNECTION_NAME}))
    unnamed = pika.BlockingConnection(_parameters(broker))
    try:
        channel = named.channel()
        channel.queue_declare(QUEUE, durable=True)
        channel.basic_publish("", QUEUE, json.dumps({"id": 1, "name": "fake artist", "sha256": "0" * 64}).encode())
        # Declared quorum explicitly: the deployment's RABBITMQ_DEFAULT_QUEUE_TYPE did not make this queue
        # quorum on the 4.4.0 image (it came up classic), so the setting cannot be relied on to do it.
        channel.queue_declare(PEEK_QUEUE, durable=True, arguments={"x-queue-type": "quorum"})
        channel.basic_publish("", PEEK_QUEUE, json.dumps({"id": 2, "name": "fake label", "sha256": "0" * 64}).encode())
        channel.basic_consume(QUEUE, lambda *_args: None, auto_ack=False)
        other = unnamed.channel()
        other.queue_declare(UNNAMED_QUEUE, durable=True)
        other.basic_consume(UNNAMED_QUEUE, lambda *_args: None, auto_ack=False)
        named.process_data_events(time_limit=1)
        unnamed.process_data_events(time_limit=1)
        yield
    finally:
        for connection in (named, unnamed):
            with contextlib.suppress(Exception):
                connection.close()


def _point_tools_at(broker: dict[str, str | int], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RABBITMQ_PROMETHEUS_URL", f"http://127.0.0.1:{broker['metrics']}")
    monkeypatch.setenv("RABBITMQ_CONTAINER", str(broker["name"]))
    monkeypatch.setenv("RABBITMQ_SAMPLE_INTERVAL", "1")


ADDRESS_PAIR = r"\d+\.\d+\.\d+\.\d+:\d+ -> \d+\.\d+\.\d+\.\d+:5672"


@pytest.mark.usefixtures("consumer")
def test_consumer_connection_names_are_read_from_the_real_broker(broker: dict[str, str | int]) -> None:
    result = queue_metrics.consumer_connections(str(broker["name"]))
    assert [c["connection_name"] for c in result[QUEUE]] == [CONNECTION_NAME]
    assert [re.fullmatch(ADDRESS_PAIR, c["connection_name"]) is not None for c in result[UNNAMED_QUEUE]] == [True]


@pytest.mark.usefixtures("consumer")
def test_check_queues_prints_named_and_unnamed_consumers(
    broker: dict[str, str | int], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _point_tools_at(broker, monkeypatch)
    assert check_queues.check_rabbitmq_queues() == 0
    out = capsys.readouterr().out
    assert f"Queue: {QUEUE}" in out
    assert f"Connection: {CONNECTION_NAME}" in out
    assert re.search(rf"Queue: {UNNAMED_QUEUE}\n(?:.*\n)*?\s+Connection: {ADDRESS_PAIR}", out)
    assert "Unavailable" not in out
    assert FAKE_PASSWORD not in out


@pytest.mark.usefixtures("consumer")
def test_monitor_queues_refreshes_and_stops_cleanly(broker: dict[str, str | int], monkeypatch: pytest.MonkeyPatch) -> None:
    _point_tools_at(broker, monkeypatch)
    process = subprocess.Popen(  # nosec B603
        [sys.executable, "-u", "-m", "groovemap_operations.monitor_queues", "1"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=os.environ.copy(),
        # A shell background job ignores SIGINT and the child inherits that: restore the default.
        preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL),
    )
    lines: list[str] = []
    refreshed = threading.Event()

    def read() -> None:
        assert process.stdout is not None
        for line in process.stdout:
            lines.append(line)
            if "Total messages across all queues" in line:
                refreshed.set()

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    try:
        assert refreshed.wait(timeout=30), "".join(lines)
        process.send_signal(signal.SIGINT)
        assert process.wait(timeout=15) == 0
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()
        reader.join(timeout=5)
    output = "".join(lines)
    assert QUEUE in output
    assert "Monitoring stopped." in output
    assert FAKE_PASSWORD not in output


@pytest.mark.usefixtures("consumer")
def test_peek_leaves_a_quorum_queue_unchanged_and_only_raises_the_acquired_count(broker: dict[str, str | int]) -> None:
    for _ in range(3):
        message = debug_message.get_message_from_queue(PEEK_QUEUE, "127.0.0.1", FAKE_USER, FAKE_PASSWORD, int(broker["amqp"]))
        assert message is not None
        assert message["name"] == "fake label"
    # Read the count with a passive declare on its own connection, once the peek connections are closed.
    # `rabbitmqctl list_queues` reads quorum-queue counters that are refreshed every few seconds, so
    # straight after the peeks it can still say 0.
    connection = pika.BlockingConnection(_parameters(broker))
    try:
        declared = connection.channel().queue_declare(PEEK_QUEUE, passive=True)
        assert declared.method.message_count == 1
    finally:
        connection.close()
    types = _docker("exec", str(broker["name"]), "rabbitmqctl", "--quiet", "--formatter", "json", "list_queues", "name", "type").stdout
    assert {row["name"]: row["type"] for row in json.loads(types)}[PEEK_QUEUE] == "quorum"
    # The README says a completed peek raises x-acquired-count and never x-delivery-count.
    connection = pika.BlockingConnection(_parameters(broker))
    try:
        method, properties, _body = connection.channel().basic_get(PEEK_QUEUE, auto_ack=False)
        assert method is not None
        headers = properties.headers or {}
        assert headers.get("x-acquired-count") == 3
        assert not headers.get("x-delivery-count")
        assert method.redelivered is True
    finally:
        connection.close()


def test_a_stopped_broker_container_gets_the_container_advice(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    name = f"groovemap-ops-it-stopped-{uuid.uuid4().hex[:8]}"
    _ensure_image()
    _docker("create", "--pull", "never", "--name", name, IMAGE)
    try:
        with pytest.raises(queue_metrics.ConsumerLookupError, match="is not running"):
            queue_metrics.consumer_connections(name)
        monkeypatch.setenv("RABBITMQ_CONTAINER", name)
        with patch.object(check_queues.queue_metrics, "fetch_queue_metrics", return_value=[_queue_with_consumer()]):
            monkeypatch.setenv("RABBITMQ_SAMPLE_INTERVAL", "1")
            assert check_queues.check_rabbitmq_queues() == 0
        out = capsys.readouterr().out
        assert "is not running" in out
        assert "Set RABBITMQ_CONTAINER" in out
    finally:
        _docker("rm", "-f", "-v", name, check=False)


def _queue_with_consumer() -> dict[str, object]:
    return {
        "name": QUEUE,
        "vhost": "/",
        "messages": 0,
        "messages_ready": 0,
        "messages_unacknowledged": 0,
        "consumers": 1,
        "acked_total": 0,
        "published_total": 0,
    }
