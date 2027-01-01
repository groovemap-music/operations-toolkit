"""Tests for groovemap_operations/check_queues.py — the RabbitMQ consumer-queue reporter."""

from __future__ import annotations

import socket
from unittest.mock import patch

import pytest
import requests

from groovemap_operations import check_queues, queue_metrics


def _queue(name: str, *, consumers: int = 0, acked: int = 0, published: int = 0) -> dict:
    return {
        "name": name,
        "vhost": "/",
        "messages": 10,
        "messages_ready": 7,
        "messages_unacknowledged": 3,
        "consumers": consumers,
        "acked_total": acked,
        "published_total": published,
    }


def _lookup(connections) -> dict:
    if isinstance(connections, Exception):
        return {"side_effect": connections}
    return {"return_value": connections}


def _run(first: list[dict], second: list[dict], connections=None):
    patches = (
        patch.object(check_queues.queue_metrics, "fetch_queue_metrics", side_effect=[first, second]),
        patch.object(check_queues.queue_metrics, "consumer_connections", **_lookup(connections)),
        patch.object(check_queues.time, "sleep"),
        patch.object(check_queues.time, "monotonic", side_effect=[100.0, 110.0]),
    )
    return patches


def _check(first, second, connections=None):
    p1, p2, p3, p4 = _run(first, second, connections)
    with p1 as fetch, p2, p3 as sleep, p4:
        assert check_queues.check_rabbitmq_queues() == 0
    return fetch, sleep


def test_renders_consumer_queues_with_rates_and_connections(capsys) -> None:
    name = "groovemap-discogs-graphinator-artists"
    first = [_queue(name, consumers=1, acked=0, published=0)]
    second = [_queue(name, consumers=1, acked=15, published=25)]
    connections = {name: [{"consumer_tag": "ctag-1", "connection_name": "conn-1"}]}
    fetch, sleep = _check(first, second, connections)

    out = capsys.readouterr().out
    assert f"Queue: {name}" in out
    assert "Total Messages: 10" in out
    assert "Ready Messages: 7" in out
    assert "Unacked Messages: 3" in out
    assert "Active Consumers: 1" in out
    assert "Ack Rate: 1.50 msg/s" in out
    assert "Publish Rate: 2.50 msg/s" in out
    assert "ctag-1" in out
    assert "conn-1" in out
    assert fetch.call_count == 2
    sleep.assert_called_once_with(queue_metrics.sample_interval())


def test_counter_reset_prints_unknown_rate(capsys) -> None:
    name = "groovemap-discogs-graphinator-artists"
    _check([_queue(name, acked=50, published=50)], [_queue(name, acked=1, published=60)])
    out = capsys.readouterr().out
    assert "Ack Rate: n/a" in out
    assert "Publish Rate: 1.00 msg/s" in out


def _failure(reason: str) -> queue_metrics.ConsumerLookupError:
    return queue_metrics.ConsumerLookupError(reason)


def test_consumer_lookup_unavailable_shows_the_real_reason(capsys) -> None:
    name = "groovemap-discogs-graphinator-artists"
    reason = "Error (argument validation): Info key(s) x are not supported"
    _check([_queue(name, consumers=1)], [_queue(name, consumers=1)], connections=_failure(reason))
    out = capsys.readouterr().out
    assert "Consumer Details:" in out
    assert "Unavailable: could not read consumers from broker container 'groovemap-rabbitmq': " + reason in out
    assert "RABBITMQ_CONTAINER" not in out


def test_consumer_lookup_unavailable_suggests_the_container_name_only_when_it_is_missing(capsys, monkeypatch) -> None:
    monkeypatch.setenv("RABBITMQ_CONTAINER", "my-broker")
    name = "groovemap-discogs-graphinator-artists"
    reason = "Error response from daemon: No such container: my-broker"
    _check([_queue(name, consumers=1)], [_queue(name, consumers=1)], connections=_failure(reason))
    out = capsys.readouterr().out
    assert "'my-broker'" in out
    assert "Set RABBITMQ_CONTAINER" in out


def test_consumer_lookup_unavailable_suggests_the_container_name_when_it_is_not_running(capsys) -> None:
    name = "groovemap-discogs-graphinator-artists"
    # Docker's wording for a container that exists but is stopped.
    reason = "Error response from daemon: container 57866105b2ea62ba8f9a154926b38321926a29995aa25ccee778f9d7b2e7768f is not running"
    _check([_queue(name, consumers=1)], [_queue(name, consumers=1)], connections=_failure(reason))
    out = capsys.readouterr().out
    assert "is not running" in out
    assert "Set RABBITMQ_CONTAINER" in out


def test_no_consumer_queues(capsys) -> None:
    with patch.object(check_queues.queue_metrics, "fetch_queue_metrics", return_value=[]) as fetch:
        assert check_queues.check_rabbitmq_queues() == 0
    assert "No consumer queues found!" in capsys.readouterr().out
    assert fetch.call_count == 1


def test_queue_without_consumers_omits_details(capsys) -> None:
    name = "groovemap-discogs-tableinator-artists"
    _check([_queue(name)], [_queue(name)])
    out = capsys.readouterr().out
    assert "tableinator" in out
    assert "Consumer Details" not in out


def test_connection_error_reports_endpoint_without_credentials(capsys, monkeypatch) -> None:
    monkeypatch.setenv("RABBITMQ_PROMETHEUS_URL", "http://user:secret@rmq.example.test:15692")
    with patch.object(check_queues.queue_metrics, "fetch_queue_metrics", side_effect=requests.ConnectionError("boom")):
        assert check_queues.check_rabbitmq_queues() == 1
    out = capsys.readouterr().err
    assert "Could not connect to RabbitMQ Prometheus endpoint at http://rmq.example.test:15692" in out
    assert "secret" not in out
    assert "rabbitmq_prometheus" in out


def test_http_error_reports_status(capsys) -> None:
    response = requests.Response()
    response.status_code = 503
    with patch.object(check_queues.queue_metrics, "fetch_queue_metrics", side_effect=requests.HTTPError(response=response)):
        assert check_queues.check_rabbitmq_queues() == 1
    assert "HTTP 503 from RabbitMQ Prometheus endpoint" in capsys.readouterr().err


def test_http_error_without_response(capsys) -> None:
    with patch.object(check_queues.queue_metrics, "fetch_queue_metrics", side_effect=requests.HTTPError()):
        assert check_queues.check_rabbitmq_queues() == 1
    assert "HTTP unknown from RabbitMQ Prometheus endpoint" in capsys.readouterr().err


def test_unexpected_error(capsys) -> None:
    with patch.object(check_queues.queue_metrics, "fetch_queue_metrics", side_effect=RuntimeError("kaput")):
        assert check_queues.check_rabbitmq_queues() == 1
    assert "Unexpected error: RuntimeError: kaput" in capsys.readouterr().err


# Fake credentials only. Each URL makes requests fail before any connection is attempted
# (InvalidSchema for a wrong or missing scheme, InvalidURL for a bad port), and requests puts
# the full URL in the exception text, so these go through the real fetch path, not a mock.
_FAKE_PASSWORD = "FAKE-pw-not-real"


@pytest.mark.parametrize(
    ("url", "endpoint"),
    [
        (f"htps://observer:{_FAKE_PASSWORD}@rabbit.example.test", "htps://rabbit.example.test"),
        (f"amqp://observer:{_FAKE_PASSWORD}@rabbit.example.test:5672", "amqp://rabbit.example.test:5672"),
        (f"observer:{_FAKE_PASSWORD}@rabbit.example.test", queue_metrics.INVALID_ENDPOINT),
        (f"http://observer:{_FAKE_PASSWORD}@rabbit.example.test:notaport", queue_metrics.INVALID_ENDPOINT),
    ],
)
def test_bad_url_request_error_never_prints_credentials(capsys, monkeypatch, url: str, endpoint: str) -> None:
    monkeypatch.setenv("RABBITMQ_PROMETHEUS_URL", url)
    with patch.object(check_queues.time, "sleep") as sleep:
        assert check_queues.check_rabbitmq_queues() == 1
    out = capsys.readouterr().err
    assert _FAKE_PASSWORD not in out
    assert "observer" not in out
    assert "Unexpected error" not in out
    assert f"Error: request to RabbitMQ Prometheus endpoint at {endpoint} failed (" in out
    assert "RABBITMQ_PROMETHEUS_URL" in out
    sleep.assert_not_called()


def test_other_request_error_reports_type_not_message(capsys, monkeypatch) -> None:
    monkeypatch.setenv("RABBITMQ_PROMETHEUS_URL", f"http://observer:{_FAKE_PASSWORD}@rmq.example.test:15692")
    error = requests.ReadTimeout(f"read timed out: http://observer:{_FAKE_PASSWORD}@rmq.example.test:15692/metrics/detailed")
    with patch.object(check_queues.queue_metrics, "fetch_queue_metrics", side_effect=error):
        assert check_queues.check_rabbitmq_queues() == 1
    out = capsys.readouterr().err
    assert "Error: request to RabbitMQ Prometheus endpoint at http://rmq.example.test:15692 failed (ReadTimeout)" in out
    assert _FAKE_PASSWORD not in out
    assert "read timed out" not in out


def test_unexpected_error_redacts_url_credentials(capsys, monkeypatch) -> None:
    url = f"http://observer:{_FAKE_PASSWORD}@rmq.example.test:15692"
    monkeypatch.setenv("RABBITMQ_PROMETHEUS_URL", url)
    with patch.object(check_queues.queue_metrics, "fetch_queue_metrics", side_effect=RuntimeError(f"bad body from {url}/metrics")):
        assert check_queues.check_rabbitmq_queues() == 1
    out = capsys.readouterr().err
    assert "Unexpected error: RuntimeError: bad body from http://rmq.example.test:15692/metrics" in out
    assert _FAKE_PASSWORD not in out
    assert "observer" not in out


def test_queues_vanish_between_samples(capsys) -> None:
    _check([_queue("groovemap-discogs-graphinator-artists")], [])
    assert "No consumer queues found!" in capsys.readouterr().out


def test_errors_go_to_stderr_not_the_report(capsys) -> None:
    with patch.object(check_queues.queue_metrics, "fetch_queue_metrics", side_effect=requests.ConnectionError("boom")):
        assert check_queues.check_rabbitmq_queues() == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("Error: Could not connect")


def test_unexpected_error_without_text_names_its_type(capsys) -> None:
    with patch.object(check_queues.queue_metrics, "fetch_queue_metrics", side_effect=RuntimeError()):
        assert check_queues.check_rabbitmq_queues() == 1
    assert capsys.readouterr().err == "Unexpected error: RuntimeError\n"


@pytest.mark.parametrize(("result", "code"), [(0, 0), (1, 1)])
def test_main_exits_with_the_check_status(result: int, code: int, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.argv", ["groovemap-check-queues"])
    with patch.object(check_queues, "check_rabbitmq_queues", return_value=result), pytest.raises(SystemExit) as exit_info:
        check_queues.main()
    assert exit_info.value.code == code


def test_console_command_exits_one_when_nothing_listens(monkeypatch) -> None:
    """The evidence scenario: nothing listening on the metrics port used to exit 0."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    monkeypatch.setattr("sys.argv", ["groovemap-check-queues"])
    # The port is closed again here, so a connection to it is refused.
    monkeypatch.setenv("RABBITMQ_PROMETHEUS_URL", f"http://127.0.0.1:{port}")
    with pytest.raises(SystemExit) as exit_info:
        check_queues.main()
    assert exit_info.value.code == 1


@pytest.mark.parametrize("text", ["abc", "0", "-1", "inf"])
def test_invalid_sample_interval_exits_two_before_contacting_the_broker(
    text: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.argv", ["groovemap-check-queues"])
    monkeypatch.setenv("RABBITMQ_SAMPLE_INTERVAL", text)
    with (
        patch("requests.sessions.Session.send") as send,
        patch.object(check_queues.queue_metrics, "fetch_queue_metrics") as fetch,
        patch.object(check_queues.time, "sleep") as sleep,
        pytest.raises(SystemExit) as exit_info,
    ):
        check_queues.main()
    assert exit_info.value.code == 2
    err = capsys.readouterr().err
    assert err == f"Error: RABBITMQ_SAMPLE_INTERVAL must be a number of seconds from 1 to 3600, not {text!r}\n"
    send.assert_not_called()
    fetch.assert_not_called()
    sleep.assert_not_called()


def test_one_second_sample_interval_is_used(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.argv", ["groovemap-check-queues"])
    monkeypatch.setenv("RABBITMQ_SAMPLE_INTERVAL", "1")
    with patch.object(check_queues, "check_rabbitmq_queues", return_value=0) as check, pytest.raises(SystemExit) as exit_info:
        check_queues.main()
    assert exit_info.value.code == 0
    check.assert_called_once_with(1.0)
