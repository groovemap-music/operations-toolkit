"""F11: the peek speaks TLS with the certificate and host name checked, proved against a local TLS server.

The certificates are throwaway: made with the ``openssl`` command in a temporary directory for each
test session, trusted by nothing else, and deleted afterwards. The server only completes the TLS
handshake and records what the client sent afterwards; it never speaks AMQP.
"""

from __future__ import annotations

import shutil
import socket
import ssl
import subprocess
import threading
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import pytest

from groovemap_operations import debug_message
from groovemap_operations._deployment import AmqpEndpoint


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

pytestmark = pytest.mark.skipif(shutil.which("openssl") is None, reason="the openssl command is needed to make throwaway certificates")


def _openssl(*args: str, cwd: Path) -> None:
    subprocess.run(["openssl", *args], cwd=cwd, check=True, capture_output=True)  # noqa: S603, S607


def _make_ca(directory: Path, name: str) -> tuple[Path, Path]:
    key, cert = directory / f"{name}.key", directory / f"{name}.pem"
    _openssl(
        "req",
        "-x509",
        "-newkey",
        "rsa:2048",
        "-nodes",
        "-keyout",
        key.name,
        "-out",
        cert.name,
        "-days",
        "2",
        "-subj",
        f"/CN=throwaway {name}",
        "-addext",
        "keyUsage=critical,keyCertSign,cRLSign",
        cwd=directory,
    )
    return key, cert


@pytest.fixture(scope="module")
def pki(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    directory = tmp_path_factory.mktemp("throwaway-pki")
    ca_key, ca_cert = _make_ca(directory, "right-ca")
    _other_key, other_cert = _make_ca(directory, "wrong-ca")
    server_key, request, server_cert = directory / "server.key", directory / "server.csr", directory / "server.pem"
    _openssl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", server_key.name, "-out", request.name, "-subj", "/CN=localhost", cwd=directory)
    certificates = {"cert": (server_cert, "IP:127.0.0.1"), "other_name_cert": (directory / "other-name.pem", "DNS:other-name.example.test")}
    for path, alt_name in certificates.values():
        (directory / "san.cnf").write_text(f"subjectAltName={alt_name}\nauthorityKeyIdentifier=keyid\n")
        _openssl(
            "x509", "-req", "-in", request.name, "-CA", ca_cert.name, "-CAkey", ca_key.name, "-CAcreateserial",
            "-out", path.name, "-days", "2", "-extfile", "san.cnf", cwd=directory,
        )  # fmt: skip
    return {"ca": ca_cert, "wrong_ca": other_cert, "cert": server_cert, "other_name_cert": certificates["other_name_cert"][0], "key": server_key}


@dataclass
class _Server:
    port: int
    handshake_completed: bool = False
    received: bytes = b""
    done: threading.Event = field(default_factory=threading.Event)


@pytest.fixture(params=["cert"])
def tls_server(pki: dict[str, Path], request: pytest.FixtureRequest) -> Iterator[_Server]:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pki[request.param], pki["key"])
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    listener.settimeout(20)
    server = _Server(port=listener.getsockname()[1])

    def serve() -> None:
        try:
            connection, _ = listener.accept()
            with connection:
                connection.settimeout(5)
                try:
                    with context.wrap_socket(connection, server_side=True) as secure:
                        server.handshake_completed = True
                        server.received = secure.recv(8)
                except ssl.SSLError, OSError:
                    pass  # the client refused the certificate
        except OSError:
            pass
        finally:
            server.done.set()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    yield server
    listener.close()
    thread.join(timeout=5)


def _peek(server: _Server, host: str, ca_file: Path | None) -> Exception:
    endpoint = AmqpEndpoint(host, server.port, "/", tls=True, ca_file=str(ca_file) if ca_file else None)
    with pytest.raises(Exception) as failure:
        debug_message._peek_message_body("q", endpoint, "fake-user", "fake-password-not-real")
    server.done.wait(10)
    return failure.value


def _causes(error: BaseException | None) -> Iterator[BaseException]:
    while error is not None:
        yield error
        error = error.__cause__ or error.__context__


def test_the_right_ca_and_host_name_complete_the_handshake_and_reach_amqp(tls_server: _Server, pki: dict[str, Path]) -> None:
    _peek(tls_server, "127.0.0.1", pki["ca"])
    assert tls_server.handshake_completed
    assert tls_server.received.startswith(b"AMQP")  # the protocol header travelled inside the TLS session


def test_a_certificate_from_the_wrong_ca_is_refused(tls_server: _Server, pki: dict[str, Path]) -> None:
    error = _peek(tls_server, "127.0.0.1", pki["wrong_ca"])
    assert not tls_server.handshake_completed
    reasons = [cause.verify_message for cause in _causes(error) if isinstance(cause, ssl.SSLCertVerificationError)]
    assert reasons
    assert "mismatch" not in reasons[0].lower(), reasons  # the chain failed, not the name


def test_a_private_ca_is_not_trusted_by_the_system_store(tls_server: _Server) -> None:
    error = _peek(tls_server, "127.0.0.1", None)
    assert not tls_server.handshake_completed
    assert any(isinstance(cause, ssl.SSLCertVerificationError) for cause in _causes(error)), repr(error)


@pytest.mark.parametrize("tls_server", ["other_name_cert"], indirect=True)
def test_a_certificate_for_another_host_name_is_refused(tls_server: _Server, pki: dict[str, Path]) -> None:
    error = _peek(tls_server, "127.0.0.1", pki["ca"])  # right CA, but the certificate names another host
    assert not tls_server.handshake_completed
    reasons = [cause.verify_message for cause in _causes(error) if isinstance(cause, ssl.SSLCertVerificationError)]
    assert reasons
    assert "mismatch" in reasons[0].lower(), reasons  # the name, not the chain, is what failed


def test_the_password_is_never_in_the_failure_text(tls_server: _Server, pki: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RABBITMQ_TLS", "true")
    monkeypatch.setenv("RABBITMQ_TLS_CA_FILE", str(pki["wrong_ca"]))
    monkeypatch.setenv("RABBITMQ_PASSWORD", "FAKE-pw-not-real")
    monkeypatch.delenv("RABBITMQ_PASSWORD_FILE", raising=False)
    with pytest.raises(debug_message.MessagePeekError) as failure:
        debug_message.get_message_from_queue("q", host="127.0.0.1", port=tls_server.port, username="fake-user")
    assert "FAKE-pw-not-real" not in str(failure.value)
    assert "CERTIFICATE_VERIFY_FAILED" in str(failure.value) or "certificate" in str(failure.value).lower()


def test_there_is_no_way_to_turn_verification_off() -> None:
    context = ssl.create_default_context()
    options = debug_message._ssl_options(AmqpEndpoint("rabbitmq.example.test", 5671, "/", tls=True))
    assert options is not None
    assert options.context.verify_mode == context.verify_mode == ssl.CERT_REQUIRED
    assert options.context.check_hostname is True
    assert options.server_hostname == "rabbitmq.example.test"
    assert debug_message._ssl_options(AmqpEndpoint("localhost", 5672, "/")) is None
