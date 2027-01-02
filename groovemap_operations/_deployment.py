"""Deployment-specific names and addresses, read from the environment.

Nothing here assumes the toolkit runs on the Docker host with the reference deployment's
names: the AMQP endpoint, the database containers, and the Compose services whose logs are
scanned are all configurable, with the reference deployment's values as defaults.
"""

from __future__ import annotations

import os
import re
from typing import NamedTuple


DEFAULT_RABBITMQ_HOST = "localhost"
DEFAULT_RABBITMQ_PORT = 5672
DEFAULT_RABBITMQ_VHOST = "/"
DEFAULT_NEO4J_CONTAINER = "groovemap-neo4j"
DEFAULT_POSTGRES_CONTAINER = "groovemap-postgres"

# The catalog pipeline's Compose services in the reference deployment.
DEFAULT_SERVICES = ("extractor-discogs", "extractor-musicbrainz", "graphinator", "tableinator", "brainzgraphinator", "brainztableinator")

# Docker container names and Compose service names both start with a letter or digit. Requiring
# that keeps a configured value from being read as a ``docker`` option (``--help``, ``-e``).
_DOCKER_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
_LIST_SEPARATOR = re.compile(r"[\s,]+")


class ConfigurationError(ValueError):
    """An environment variable holds a value the toolkit cannot use; the text names it and is safe to print."""


class AmqpEndpoint(NamedTuple):
    host: str
    port: int
    virtual_host: str

    def __str__(self) -> str:
        return f"{self.host}:{self.port}, vhost {self.virtual_host!r}"


def _setting(name: str) -> str | None:
    """Return a variable's stripped value, treating unset and blank alike."""
    value = os.environ.get(name, "").strip()
    return value or None


def amqp_endpoint() -> AmqpEndpoint:
    """Return the broker's AMQP host, port and virtual host from ``RABBITMQ_HOST``/``PORT``/``VHOST``."""
    port_text = _setting("RABBITMQ_PORT")
    port = DEFAULT_RABBITMQ_PORT
    if port_text is not None:
        if not port_text.isdigit() or not 1 <= int(port_text) <= 65535:
            raise ConfigurationError(f"RABBITMQ_PORT must be a port number from 1 to 65535, not {port_text!r}")
        port = int(port_text)
    # The vhost is not stripped of its own characters: "/" and "groovemap" are both valid names.
    virtual_host = os.environ.get("RABBITMQ_VHOST") or DEFAULT_RABBITMQ_VHOST
    return AmqpEndpoint(_setting("RABBITMQ_HOST") or DEFAULT_RABBITMQ_HOST, port, virtual_host)


def _docker_name(variable: str, value: str) -> str:
    if not _DOCKER_NAME.match(value):
        raise ConfigurationError(f"{variable} has an invalid Docker name {value!r}")
    return value


def neo4j_container() -> str:
    """Return the Neo4j container that runs ``cypher-shell`` (``NEO4J_CONTAINER``)."""
    return _docker_name("NEO4J_CONTAINER", _setting("NEO4J_CONTAINER") or DEFAULT_NEO4J_CONTAINER)


def postgres_container() -> str:
    """Return the PostgreSQL container that runs ``psql`` (``POSTGRES_CONTAINER``)."""
    return _docker_name("POSTGRES_CONTAINER", _setting("POSTGRES_CONTAINER") or DEFAULT_POSTGRES_CONTAINER)


def services_are_default() -> bool:
    """Return True when ``GROOVEMAP_SERVICES`` is unset or blank, so the reference list is in use."""
    return _setting("GROOVEMAP_SERVICES") is None


def log_services() -> list[str]:
    """Return the Compose services whose logs are scanned (``GROOVEMAP_SERVICES``).

    The variable is a comma- or whitespace-separated list; repeats are dropped. Unset or blank
    means the reference deployment's six pipeline services.
    """
    value = _setting("GROOVEMAP_SERVICES")
    if value is None:
        return list(DEFAULT_SERVICES)
    services: list[str] = []
    for name in _LIST_SEPARATOR.split(value):
        if name and name not in services:
            services.append(_docker_name("GROOVEMAP_SERVICES", name))
    if not services:
        raise ConfigurationError(f"GROOVEMAP_SERVICES names no services: {value!r}")
    return services
