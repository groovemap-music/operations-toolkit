"""Tests for groovemap_operations/_deployment.py — the deployment's names and addresses come from the environment.

The defaults are the reference deployment's; every one of them can be overridden, so the
toolkit is not tied to the Docker host or to fixed container and service names.
"""

from __future__ import annotations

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
    assert endpoint == AmqpEndpoint("rabbitmq.example.test", 5673, "groovemap")
    assert str(endpoint) == "rabbitmq.example.test:5673, vhost 'groovemap'"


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
@pytest.mark.parametrize(("variable", "reader"), [("NEO4J_CONTAINER", "neo4j_container"), ("POSTGRES_CONTAINER", "postgres_container")])
def test_a_container_name_that_docker_would_read_as_an_option_is_refused(
    variable: str, reader: str, value: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(variable, value)
    with pytest.raises(ConfigurationError, match=rf"^{variable} has an invalid Docker name "):
        getattr(_deployment, reader)()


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
    with pytest.raises(ConfigurationError, match=r"^GROOVEMAP_SERVICES has an invalid Docker name '--since=999m'$"):
        _deployment.log_services()


def test_log_services_refuses_a_list_without_names(monkeypatch: pytest.MonkeyPatch) -> None:
    """Scanning no services would print a clean report that observed nothing."""
    monkeypatch.setenv("GROOVEMAP_SERVICES", " , ,")
    with pytest.raises(ConfigurationError, match="GROOVEMAP_SERVICES names no services"):
        _deployment.log_services()
