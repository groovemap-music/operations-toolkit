"""Deployment-specific names and addresses, read from the environment.

Nothing here assumes the toolkit runs on the Docker host with the reference deployment's
names: the AMQP endpoint, the database containers, and the Compose services whose logs are
scanned are all configurable, with the reference deployment's values as defaults.
"""

from __future__ import annotations

import ipaddress
import os
import re
from pathlib import Path
from typing import NamedTuple


DEFAULT_RABBITMQ_HOST = "localhost"
DEFAULT_RABBITMQ_PORT = 5672
DEFAULT_RABBITMQ_TLS_PORT = 5671
DEFAULT_RABBITMQ_VHOST = "/"
DEFAULT_NEO4J_CONTAINER = "groovemap-neo4j"
DEFAULT_POSTGRES_CONTAINER = "groovemap-postgres"
DEFAULT_RABBITMQ_CONTAINER = "groovemap-rabbitmq"

# The catalog pipeline's Compose services in the reference deployment.
DEFAULT_SERVICES = ("extractor-discogs", "extractor-musicbrainz", "graphinator", "tableinator", "brainzgraphinator", "brainztableinator")

# Docker container names and Compose service names both start with a letter or digit. Requiring
# that keeps a configured value from being read as a ``docker`` option (``--help``, ``-e``).
_DOCKER_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
_TRUE = frozenset({"1", "true", "yes", "on"})
_FALSE = frozenset({"0", "false", "no", "off"})
_LIST_SEPARATOR = re.compile(r"[\s,]+")


class ConfigurationError(ValueError):
    """An environment variable holds a value the toolkit cannot use; the text names it and is safe to print."""


class AmqpEndpoint(NamedTuple):
    host: str
    port: int
    virtual_host: str
    tls: bool = False
    ca_file: str | None = None

    def __str__(self) -> str:
        secure = ", TLS" if self.tls else ""
        return f"{self.host}:{self.port}, vhost {self.virtual_host!r}{secure}"


def _setting(name: str) -> str | None:
    """Return a variable's stripped value, treating unset and blank alike."""
    value = os.environ.get(name, "").strip()
    return value or None


def _flag(name: str) -> bool | None:
    """Return a yes/no variable as a bool, or None when unset or blank."""
    text = _setting(name)
    if text is None:
        return None
    if text.lower() in _TRUE:
        return True
    if text.lower() in _FALSE:
        return False
    raise ConfigurationError(f"{name} must be true or false, not {text!r}")


def is_loopback(host: str) -> bool:
    """Return True for ``localhost`` and for a loopback IP address, where a login never crosses a network."""
    name = host.strip("[]").lower().rstrip(".")
    if name == "localhost":
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


def amqp_endpoint(host: str | None = None, port: int | None = None, virtual_host: str | None = None) -> AmqpEndpoint:
    """Return the broker's AMQP endpoint: each argument given, else ``RABBITMQ_HOST``/``PORT``/``VHOST``.

    TLS follows ``RABBITMQ_TLS``: unset means on for every host except loopback, so a login is
    encrypted unless it stays on this machine. ``RABBITMQ_TLS=false`` to a host that is not
    loopback is refused unless ``RABBITMQ_ALLOW_PLAINTEXT=true`` says the network is private. With
    TLS the port defaults to 5671, and ``RABBITMQ_TLS_CA_FILE`` names a private CA; the
    certificate and host name are always checked. The refusal never prints a credential.
    """
    host = host or _setting("RABBITMQ_HOST") or DEFAULT_RABBITMQ_HOST
    tls_setting = _flag("RABBITMQ_TLS")
    tls = (not is_loopback(host)) if tls_setting is None else tls_setting
    if not tls and not is_loopback(host) and not _flag("RABBITMQ_ALLOW_PLAINTEXT"):
        raise ConfigurationError(
            f"RABBITMQ_TLS=false would send the RabbitMQ login to {host} unencrypted; "
            "unset it to use TLS, or set RABBITMQ_ALLOW_PLAINTEXT=true for a private network you trust"
        )
    if port is None:
        port_text = _setting("RABBITMQ_PORT")
        port = DEFAULT_RABBITMQ_TLS_PORT if tls else DEFAULT_RABBITMQ_PORT
        if port_text is not None:
            if not port_text.isdigit() or not 1 <= int(port_text) <= 65535:
                raise ConfigurationError(f"RABBITMQ_PORT must be a port number from 1 to 65535, not {port_text!r}")
            port = int(port_text)
    # The vhost is not stripped of its own characters: "/" and "groovemap" are both valid names.
    virtual_host = virtual_host or os.environ.get("RABBITMQ_VHOST") or DEFAULT_RABBITMQ_VHOST
    ca_file = _setting("RABBITMQ_TLS_CA_FILE") if tls else None
    if ca_file is not None and not Path(ca_file).is_file():
        raise ConfigurationError(f"RABBITMQ_TLS_CA_FILE is not a readable file: {ca_file!r}")
    return AmqpEndpoint(host, port, virtual_host, tls, ca_file)


def _docker_name(variable: str, value: str) -> str:
    """Return ``value`` when Docker can only read it as a name, else refuse it without echoing it.

    The refusal never prints the value: a setting pasted into the wrong variable may be a credential.
    """
    if not _DOCKER_NAME.match(value):
        raise ConfigurationError(
            f"{variable} has an invalid Docker name: it must start with a letter or digit and hold only letters, digits, '_', '.' and '-'"
        )
    return value


def container_name(variable: str, default: str) -> str:
    """Return the container named by ``variable`` (``default`` when unset or blank), checked as a Docker name.

    Every container setting goes through this one rule before it reaches ``docker``.
    """
    return _docker_name(variable, _setting(variable) or default)


def neo4j_container() -> str:
    """Return the Neo4j container that runs ``cypher-shell`` (``NEO4J_CONTAINER``)."""
    return container_name("NEO4J_CONTAINER", DEFAULT_NEO4J_CONTAINER)


def postgres_container() -> str:
    """Return the PostgreSQL container that runs ``psql`` (``POSTGRES_CONTAINER``)."""
    return container_name("POSTGRES_CONTAINER", DEFAULT_POSTGRES_CONTAINER)


def rabbitmq_container() -> str:
    """Return the broker container that runs ``rabbitmqctl`` (``RABBITMQ_CONTAINER``)."""
    return container_name("RABBITMQ_CONTAINER", DEFAULT_RABBITMQ_CONTAINER)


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
        raise ConfigurationError("GROOVEMAP_SERVICES names no services")
    return services
