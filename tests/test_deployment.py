"""Tests for groovemap_operations/_deployment.py — the deployment's names and addresses come from the environment.

The defaults are the reference deployment's; every one of them can be overridden, so the
toolkit is not tied to the Docker host or to fixed container and service names.
"""

from __future__ import annotations

from pathlib import Path  # noqa: TC003

import pytest

from groovemap_operations import _deployment
from groovemap_operations._deployment import AmqpEndpoint, ConfigurationError


def test_defaults_are_the_reference_deployment() -> None:
    assert _deployment.amqp_endpoint() == AmqpEndpoint("localhost", 5672, "/")
    assert _deployment.neo4j_container() == "groovemap-neo4j"
    assert _deployment.postgres_container() == "groovemap-postgres"
    assert _deployment.log_services() == [
        "extractor-discogs",
        "extractor-musicbrainz",
        "graphinator",
        "tableinator",
        "brainzgraphinator",
        "brainztableinator",
    ]


def test_amqp_endpoint_reads_host_port_and_vhost(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RABBITMQ_HOST", "rabbitmq.example.test")
    monkeypatch.setenv("RABBITMQ_PORT", "5673")
    monkeypatch.setenv("RABBITMQ_VHOST", "groovemap")
    endpoint = _deployment.amqp_endpoint()
    assert endpoint == AmqpEndpoint("rabbitmq.example.test", 5673, "groovemap", tls=True)
    assert str(endpoint) == "rabbitmq.example.test:5673, vhost 'groovemap', TLS"


def test_blank_settings_use_the_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("RABBITMQ_HOST", "RABBITMQ_PORT", "RABBITMQ_VHOST", "NEO4J_CONTAINER", "POSTGRES_CONTAINER", "GROOVEMAP_SERVICES"):
        monkeypatch.setenv(name, "")
    assert _deployment.amqp_endpoint() == AmqpEndpoint("localhost", 5672, "/")
    assert _deployment.neo4j_container() == "groovemap-neo4j"
    assert _deployment.postgres_container() == "groovemap-postgres"
    assert _deployment.log_services() == list(_deployment.DEFAULT_SERVICES)


@pytest.mark.parametrize("value", ["amqp", "0", "65536", "-1", "5672.0", "56 72"])
def test_amqp_endpoint_rejects_a_port_that_is_not_a_port_number(value: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RABBITMQ_PORT", value)
    with pytest.raises(ConfigurationError, match=r"^RABBITMQ_PORT must be a port number from 1 to 65535, not "):
        _deployment.amqp_endpoint()


def test_database_containers_are_read_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEO4J_CONTAINER", "deployment-neo4j-1")
    monkeypatch.setenv("POSTGRES_CONTAINER", "deployment-postgres-1")
    assert _deployment.neo4j_container() == "deployment-neo4j-1"
    assert _deployment.postgres_container() == "deployment-postgres-1"


@pytest.mark.parametrize("value", ["--help", "-e", "pg;rm", "two words", "_leading"])
@pytest.mark.parametrize(
    ("variable", "reader"),
    [
        ("NEO4J_CONTAINER", "neo4j_container"),
        ("POSTGRES_CONTAINER", "postgres_container"),
        ("RABBITMQ_CONTAINER", "rabbitmq_container"),
    ],
)
def test_a_container_name_that_docker_would_read_as_an_option_is_refused(
    variable: str, reader: str, value: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(variable, value)
    with pytest.raises(ConfigurationError, match=rf"^{variable} has an invalid Docker name") as refusal:
        getattr(_deployment, reader)()
    assert value not in str(refusal.value)  # a setting pasted into the wrong variable may be a credential


@pytest.mark.parametrize("value", ["--privileged", "-e"])
def test_the_broker_container_name_is_checked_before_it_reaches_docker(value: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """F9: RABBITMQ_CONTAINER=--privileged used to become `docker exec --privileged ...`."""
    from groovemap_operations import queue_metrics

    monkeypatch.setenv("RABBITMQ_CONTAINER", value)
    calls: list[list[str]] = []
    with pytest.raises(ConfigurationError, match=r"^RABBITMQ_CONTAINER has an invalid Docker name"):
        queue_metrics.consumer_connections(run=lambda argv, **_: calls.append(argv))
    assert calls == []


def test_a_blank_broker_container_uses_the_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RABBITMQ_CONTAINER", "  ")
    assert _deployment.rabbitmq_container() == "groovemap-rabbitmq"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("ingest-discogs", ["ingest-discogs"]),
        ("ingest-discogs,ingest-musicbrainz", ["ingest-discogs", "ingest-musicbrainz"]),
        (" ingest-discogs ,  ingest-musicbrainz\tgraph_writer ", ["ingest-discogs", "ingest-musicbrainz", "graph_writer"]),
        ("graphinator graphinator,tableinator", ["graphinator", "tableinator"]),
    ],
)
def test_log_services_reads_a_comma_or_space_separated_list(value: str, expected: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GROOVEMAP_SERVICES", value)
    assert _deployment.log_services() == expected


def test_log_services_refuses_an_option_shaped_name(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GROOVEMAP_SERVICES", "graphinator,--since=999m")
    with pytest.raises(
        ConfigurationError,
        match=r"^GROOVEMAP_SERVICES has an invalid Docker name: it\ must\ start\ with\ a\ letter\ or\ digit\ and\ hold\ only\ letters,\ digits,\ '_',\ '\.'\ and\ '\-'$",
    ):
        _deployment.log_services()


def test_log_services_refuses_a_list_without_names(monkeypatch: pytest.MonkeyPatch) -> None:
    """Scanning no services would print a clean report that observed nothing."""
    monkeypatch.setenv("GROOVEMAP_SERVICES", " , ,")
    with pytest.raises(ConfigurationError, match="GROOVEMAP_SERVICES names no services"):
        _deployment.log_services()


@pytest.mark.parametrize("host", ["localhost", "LOCALHOST", "127.0.0.1", "127.1.2.3", "::1", "[::1]"])
def test_loopback_hosts_use_plain_amqp_by_default(host: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RABBITMQ_HOST", host)
    endpoint = _deployment.amqp_endpoint()
    assert (endpoint.tls, endpoint.port) == (False, 5672)


@pytest.mark.parametrize("host", ["rabbitmq.example.test", "10.0.0.5", "rabbitmq"])
def test_any_other_host_uses_tls_on_the_tls_port_by_default(host: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RABBITMQ_HOST", host)
    endpoint = _deployment.amqp_endpoint()
    assert (endpoint.tls, endpoint.port) == (True, 5671)


def test_a_clear_login_to_another_host_is_refused_without_naming_a_credential(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RABBITMQ_HOST", "rabbitmq.example.test")
    monkeypatch.setenv("RABBITMQ_TLS", "false")
    monkeypatch.setenv("RABBITMQ_PASSWORD", "FAKE-pw-not-real")
    with pytest.raises(ConfigurationError, match=r"unencrypted") as refusal:
        _deployment.amqp_endpoint()
    assert "rabbitmq.example.test" in str(refusal.value)
    assert "FAKE-pw-not-real" not in str(refusal.value)


def test_a_clear_login_is_allowed_only_when_the_operator_says_the_network_is_private(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RABBITMQ_HOST", "rabbitmq.example.test")
    monkeypatch.setenv("RABBITMQ_TLS", "false")
    monkeypatch.setenv("RABBITMQ_ALLOW_PLAINTEXT", "true")
    endpoint = _deployment.amqp_endpoint()
    assert (endpoint.tls, endpoint.port) == (False, 5672)


def test_tls_can_be_forced_on_for_loopback_and_reads_a_private_ca(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    ca = tmp_path / "ca.pem"
    ca.write_text("not a real certificate\n")
    monkeypatch.setenv("RABBITMQ_TLS", "yes")
    monkeypatch.setenv("RABBITMQ_TLS_CA_FILE", str(ca))
    endpoint = _deployment.amqp_endpoint()
    assert (endpoint.host, endpoint.port, endpoint.tls, endpoint.ca_file) == ("localhost", 5671, True, str(ca))


def test_a_missing_ca_file_and_a_bad_tls_flag_are_configuration_errors(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("RABBITMQ_TLS", "true")
    monkeypatch.setenv("RABBITMQ_TLS_CA_FILE", str(tmp_path / "absent.pem"))
    with pytest.raises(ConfigurationError, match="RABBITMQ_TLS_CA_FILE is not a readable file"):
        _deployment.amqp_endpoint()
    monkeypatch.setenv("RABBITMQ_TLS", "maybe")
    with pytest.raises(ConfigurationError, match="RABBITMQ_TLS must be true or false"):
        _deployment.amqp_endpoint()
