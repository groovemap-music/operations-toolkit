"""Tests for groovemap_operations/system_monitor.py — the whole-system status dashboard.

Pins the repository subprocess-timeout contract (every ``subprocess.run`` passes
``timeout=`` and both ``CalledProcessError`` and ``TimeoutExpired`` are caught)
and the split extractor service names used when scanning logs.
"""

from __future__ import annotations

import subprocess
from contextlib import contextmanager
from typing import TYPE_CHECKING
from unittest.mock import MagicMock, patch

import pytest
import requests

from groovemap_operations import system_monitor
from groovemap_operations._transport import ObservationError


if TYPE_CHECKING:
    from collections.abc import Callable, Iterator


# Fake credentials and stderr as Docker, cypher-shell and psql print them.
_FAKE_PASSWORD = "FAKE-pw-not-real"
_NO_PROJECT = "no configuration file provided: not found\n"
_NO_NEO4J = "Error response from daemon: No such container: groovemap-neo4j\n"
_WRONG_ROLE = 'psql: error: connection to server on socket "/var/run/postgresql/.s.PGSQL.5432" failed: FATAL:  role "nobody" does not exist\n'


def _completed(stdout: str) -> MagicMock:
    result = MagicMock()
    result.stdout = stdout
    return result


# --------------------------------------------------------------------------- #
# get_docker_stats
# --------------------------------------------------------------------------- #
def test_get_docker_stats_json_array() -> None:
    payload = '[{"Name": "a"}, {"Name": "b"}]'
    with patch.object(system_monitor.subprocess, "run", return_value=_completed(payload)) as run:
        result = system_monitor.get_docker_stats()
    assert result == [{"Name": "a"}, {"Name": "b"}]
    assert run.call_args.kwargs["timeout"] == 60


def test_get_docker_stats_json_lines() -> None:
    payload = '{"Name": "a"}\n{"Name": "b"}\n'
    with patch.object(system_monitor.subprocess, "run", return_value=_completed(payload)):
        result = system_monitor.get_docker_stats()
    assert result == [{"Name": "a"}, {"Name": "b"}]


def test_get_docker_stats_no_containers_is_an_empty_list() -> None:
    with patch.object(system_monitor.subprocess, "run", return_value=_completed("")):
        assert system_monitor.get_docker_stats() == []


def test_get_docker_stats_no_compose_project_raises_dockers_stderr() -> None:
    """The evidence: no Compose project printed only "Unable to fetch container status"."""
    exc = subprocess.CalledProcessError(1, ["docker"], stderr=_NO_PROJECT)
    with patch.object(system_monitor.subprocess, "run", side_effect=exc), pytest.raises(ObservationError) as raised:
        system_monitor.get_docker_stats()
    assert str(raised.value) == "no configuration file provided: not found"


def test_get_docker_stats_timeout() -> None:
    with (
        patch.object(system_monitor.subprocess, "run", side_effect=subprocess.TimeoutExpired(["docker"], 60)),
        pytest.raises(ObservationError, match="timed out after 60 seconds"),
    ):
        system_monitor.get_docker_stats()


def test_get_docker_stats_unreadable_output() -> None:
    with (
        patch.object(system_monitor.subprocess, "run", return_value=_completed("not json")),
        pytest.raises(ObservationError, match="JSONDecodeError"),
    ):
        system_monitor.get_docker_stats()


# --------------------------------------------------------------------------- #
# get_queue_stats
# --------------------------------------------------------------------------- #
def test_get_queue_stats_success() -> None:
    with patch.object(system_monitor.queue_metrics, "fetch_queue_metrics", return_value=[{"name": "q"}]) as fetch:
        assert system_monitor.get_queue_stats(base_url="http://prom:15692") == [{"name": "q"}]
    fetch.assert_called_once_with("http://prom:15692")


def test_get_queue_stats_error_names_the_endpoint_without_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RABBITMQ_PROMETHEUS_URL", f"http://observer:{_FAKE_PASSWORD}@rmq.example.test:15692")
    error = requests.ConnectionError(f"refused: http://observer:{_FAKE_PASSWORD}@rmq.example.test:15692/metrics/detailed")
    with patch.object(system_monitor.queue_metrics, "fetch_queue_metrics", side_effect=error), pytest.raises(ObservationError) as raised:
        system_monitor.get_queue_stats()
    assert str(raised.value) == "could not connect to http://rmq.example.test:15692 (ConnectionError)"


# --------------------------------------------------------------------------- #
# get_service_logs
# --------------------------------------------------------------------------- #
def test_get_service_logs_success() -> None:
    with patch.object(system_monitor.subprocess, "run", return_value=_completed("log line")) as run:
        assert system_monitor.get_service_logs("graphinator", 5) == "log line"
    assert run.call_args.kwargs["timeout"] == 60
    assert "--tail=5" in run.call_args.args[0]


def test_get_service_logs_error() -> None:
    with (
        patch.object(system_monitor.subprocess, "run", side_effect=subprocess.TimeoutExpired(["docker"], 60)),
        pytest.raises(ObservationError, match="timed out after 60 seconds"),
    ):
        system_monitor.get_service_logs("graphinator")


# --------------------------------------------------------------------------- #
# check_neo4j_status / check_postgres_status
# --------------------------------------------------------------------------- #
def test_check_neo4j_status_success() -> None:
    labels = _completed('label\n"Release"\n"Artist"\n')
    counts = _completed('label, count\n"Release", 5\n"Artist", 2\n')
    with patch.object(system_monitor.subprocess, "run", side_effect=[labels, counts]) as run:
        assert system_monitor.check_neo4j_status() == 'label, count\n"Release", 5\n"Artist", 2\n'
    assert run.call_count == 2
    assert all(call.kwargs["timeout"] == 60 for call in run.call_args_list)
    first, second = (call.args[0][-1] for call in run.call_args_list)
    assert first == system_monitor._labels_query()
    assert second == system_monitor.build_node_count_query(["Release", "Artist"])


def test_cypher_shell_runs_in_read_access_mode() -> None:
    with patch.object(system_monitor.subprocess, "run", return_value=_completed("x")) as run:
        system_monitor._cypher_shell("groovemap-neo4j", "CALL db.labels() YIELD label RETURN label", {})
    argv = run.call_args.args[0]
    assert argv[argv.index("--access-mode") + 1] == "read"
    assert argv.index("--access-mode") < argv.index("--format")


def test_check_neo4j_status_keeps_labels_with_newlines_and_separators() -> None:
    labels = _completed('label\n"new%0Aline"\n"u2028%E2%80%A8x"\n"ctl%01x"\n')
    counts = _completed('label, count\n"new%0Aline", 2\n"u2028%E2%80%A8x", 1\n"ctl%01x", 1\n')
    with patch.object(system_monitor.subprocess, "run", side_effect=[labels, counts]) as run:
        assert system_monitor.check_neo4j_status() == counts.stdout
    query = run.call_args_list[1].args[0][-1]
    assert "MATCH (n:`new\nline`)" in query
    assert "MATCH (n:`u2028\u2028x`)" in query
    assert "MATCH (n:`ctl\x01x`)" in query
    assert "RETURN 'new%0Aline' AS label" in query


def test_check_neo4j_status_no_labels_skips_count_query() -> None:
    with patch.object(system_monitor.subprocess, "run", return_value=_completed("label\n")) as run:
        assert system_monitor.check_neo4j_status() == "label, count\n"
    assert run.call_count == 1


def test_node_count_query_never_scans_all_nodes() -> None:
    query = system_monitor.build_node_count_query(["Release", "Artist"])
    assert "MATCH (n)" not in query
    assert "labels(n)" not in query
    # Each count(n) is alone in its RETURN so Neo4j plans NodeCountFromCountStore.
    assert "CALL () { MATCH (n:`Release`) RETURN count(n) AS count } RETURN 'Release' AS label, count" in query
    assert "CALL () { MATCH (n:`Artist`) RETURN count(n) AS count } RETURN 'Artist' AS label, count" in query
    assert query.count("UNION ALL") == 1
    assert query.endswith("RETURN label, count ORDER BY count DESC LIMIT 10")


def test_node_count_query_quotes_hostile_labels() -> None:
    query = system_monitor.build_node_count_query(["We`ird", "it's"])
    assert "MATCH (n:`We``ird`)" in query
    assert "RETURN 'We`ird' AS label" in query
    assert "RETURN 'it\\'s' AS label" in query


def test_parse_labels_skips_header_and_decodes() -> None:
    assert system_monitor._parse_labels('label\n"Release"\n"We`ird"\n"a%22b"\n"back%5Cslash"\n') == [
        "Release",
        "We`ird",
        'a"b',
        "back\\slash",
    ]
    assert system_monitor._parse_labels("") == []


ODD_LABELS = [
    "new\nline",
    "tab\there",
    "cr\rhere",
    "ctl\x01x",
    "del\x7fx",
    "u0085\x85x",
    "u2028\u2028x",
    "u2029\u2029x",
    'quote"x',
    "back\\slash",
    "pct%x",
    "pct%22literal",
    "We`ird",
    "it's",
    "emoji 🎵",
]


def test_encode_decode_round_trips_every_odd_label() -> None:
    for label in ODD_LABELS:
        encoded = system_monitor._encode_label(label)
        assert "\n" not in encoded and "\r" not in encoded
        assert not any(char < " " or char in "\x7f\x85\u2028\u2029" for char in encoded), label
        assert system_monitor._decode_label(encoded) == label


def test_labels_query_encodes_in_cypher_and_parses_back() -> None:
    query = system_monitor._labels_query()
    assert query.startswith("CALL db.labels() YIELD label RETURN replace(")
    assert query.endswith(" AS label")
    # Cypher-side encoding must match the Python-side encoding that the count query uses.
    simulated = "\n".join(["label", *(f'"{system_monitor._encode_label(label)}"' for label in ODD_LABELS)])
    assert system_monitor._parse_labels(simulated) == ODD_LABELS


def test_postgres_query_uses_relid_not_unquoted_name() -> None:
    with patch.object(system_monitor.subprocess, "run", return_value=_completed("x")) as run:
        system_monitor.check_postgres_status()
    sql = run.call_args.args[0][-1]
    assert "pg_relation_size(relid)" in sql
    assert "||'.'||" not in sql


def test_check_neo4j_status_no_such_container_raises_dockers_stderr() -> None:
    """The evidence: a missing container printed "Unable to connect to Neo4j"."""
    exc = subprocess.CalledProcessError(1, ["docker"], stderr=_NO_NEO4J)
    with patch.object(system_monitor.subprocess, "run", side_effect=exc), pytest.raises(ObservationError) as raised:
        system_monitor.check_neo4j_status()
    assert str(raised.value) == "Error response from daemon: No such container: groovemap-neo4j"


def test_check_neo4j_status_error_without_stderr() -> None:
    exc = subprocess.CalledProcessError(2, ["docker"], stderr="")
    with patch.object(system_monitor.subprocess, "run", side_effect=exc), pytest.raises(ObservationError, match=r"^exit status 2$"):
        system_monitor.check_neo4j_status()


def test_check_neo4j_status_error_never_contains_the_password(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEO4J_PASSWORD", _FAKE_PASSWORD)
    monkeypatch.delenv("NEO4J_PASSWORD_FILE", raising=False)
    exc = subprocess.CalledProcessError(1, ["docker"], stderr=f"auth failed for neo4j/{_FAKE_PASSWORD}\n")
    with patch.object(system_monitor.subprocess, "run", side_effect=exc), pytest.raises(ObservationError) as raised:
        system_monitor.check_neo4j_status()
    assert str(raised.value) == "auth failed for neo4j/***"


def test_check_postgres_status_success() -> None:
    with patch.object(system_monitor.subprocess, "run", return_value=_completed("relname | size")):
        assert system_monitor.check_postgres_status() == "relname | size"


def test_check_postgres_status_wrong_role_raises_psqls_stderr() -> None:
    """The evidence: a wrong role printed "Unable to connect to PostgreSQL"."""
    exc = subprocess.CalledProcessError(2, ["docker"], stderr=_WRONG_ROLE)
    with patch.object(system_monitor.subprocess, "run", side_effect=exc), pytest.raises(ObservationError) as raised:
        system_monitor.check_postgres_status()
    assert str(raised.value) == _WRONG_ROLE.splitlines()[0]


def test_check_postgres_status_timeout() -> None:
    with (
        patch.object(system_monitor.subprocess, "run", side_effect=subprocess.TimeoutExpired(["docker"], 60)),
        pytest.raises(ObservationError, match="timed out after 60 seconds"),
    ):
        system_monitor.check_postgres_status()


# --------------------------------------------------------------------------- #
# monitor_system (integration over the mocked collectors)
# --------------------------------------------------------------------------- #
def test_monitor_system_all_healthy(capsys) -> None:
    containers = [{"Name": "groovemap-graphinator", "State": "running", "Health": "healthy"}]
    queues = [{"name": "groovemap-discogs-artists", "messages_ready": 2, "messages_unacknowledged": 1, "messages": 3}]
    with (
        patch.object(system_monitor, "get_docker_stats", return_value=containers),
        patch.object(system_monitor, "get_queue_stats", return_value=queues),
        patch.object(system_monitor, "check_neo4j_status", return_value="neo4j ok"),
        patch.object(system_monitor, "check_postgres_status", return_value="pg ok"),
        patch.object(system_monitor, "get_service_logs", return_value="INFO all good"),
    ):
        assert system_monitor.monitor_system() == 0

    captured = capsys.readouterr()
    assert captured.err == ""
    out = captured.out
    assert "groovemap-graphinator" in out
    assert "Total messages: 3" in out
    assert "neo4j ok" in out
    assert "pg ok" in out
    assert "No recent errors found" in out


def test_monitor_system_honors_overridden_queue_prefixes(capsys) -> None:
    """The queue filter and display shortening must both follow configured prefixes.

    DISCOGS_EXCHANGE_PREFIX / MUSICBRAINZ_EXCHANGE_PREFIX. With the prefixes hardcoded,
    an override made the filter match nothing and the monitor reported an empty broker."""
    queues = [
        {"name": "staging-discogs-graphinator-artists", "messages_ready": 2, "messages_unacknowledged": 1, "messages": 3},
        {"name": "staging-musicbrainz-brainztableinator-releases", "messages_ready": 0, "messages_unacknowledged": 0, "messages": 4},
    ]
    with (
        patch.object(system_monitor, "DISCOGS_EXCHANGE_PREFIX", "staging-discogs"),
        patch.object(system_monitor, "MUSICBRAINZ_EXCHANGE_PREFIX", "staging-musicbrainz"),
        patch.object(system_monitor, "get_docker_stats", return_value=[]),
        patch.object(system_monitor, "get_queue_stats", return_value=queues),
        patch.object(system_monitor, "check_neo4j_status", return_value="neo4j ok"),
        patch.object(system_monitor, "check_postgres_status", return_value="pg ok"),
        patch.object(system_monitor, "get_service_logs", return_value="INFO all good"),
    ):
        assert system_monitor.monitor_system() == 0

    out = capsys.readouterr().out
    assert "No containers in the Compose project" in out
    assert "Total messages: 7" in out
    # Labels are shortened using the overridden prefixes, not left fully qualified.
    assert "graphinator-artists" in out
    assert "mb-brainztableinator-releases" in out
    assert "staging-discogs-graphinator-artists" not in out


def _raise(cause: str) -> Callable[..., None]:
    def collector(*_args: object) -> None:
        raise ObservationError(cause)

    return collector


def test_monitor_system_all_unavailable_shows_each_cause_and_returns_one(capsys) -> None:
    def fake_logs(service: str, _lines: int = 20) -> str:
        if service == "tableinator":
            raise ObservationError('service "tableinator" is not running')
        return "ERROR something Failed badly" if service == "graphinator" else ""

    with (
        patch.object(system_monitor, "get_docker_stats", side_effect=_raise("no configuration file provided: not found")),
        patch.object(system_monitor, "get_queue_stats", side_effect=_raise("could not connect to http://localhost:15692 (ConnectionError)")),
        patch.object(system_monitor, "check_neo4j_status", side_effect=_raise("Error response from daemon: No such container: groovemap-neo4j")),
        patch.object(system_monitor, "check_postgres_status", side_effect=_raise(_WRONG_ROLE.splitlines()[0])),
        patch.object(system_monitor, "get_service_logs", side_effect=fake_logs),
    ):
        assert system_monitor.monitor_system() == 1

    captured = capsys.readouterr()
    out = captured.out
    assert "Unable to fetch container status: no configuration file provided: not found" in out
    assert "Unable to fetch queue data: could not connect to http://localhost:15692 (ConnectionError)" in out
    assert "Unable to query Neo4j: Error response from daemon: No such container: groovemap-neo4j" in out
    assert f"Unable to query PostgreSQL: {_WRONG_ROLE.splitlines()[0]}" in out
    assert 'tableinator: could not read logs: service "tableinator" is not running' in out
    assert "graphinator:" in out
    assert "No recent errors found" not in out
    assert captured.err == "Error: could not observe containers, RabbitMQ queues, Neo4j, PostgreSQL, logs of 1 of 6 services\n"


def test_monitor_system_unreadable_logs_are_not_reported_as_no_errors(capsys) -> None:
    """A log read failure used to return "" and print "No recent errors found"."""
    with (
        patch.object(system_monitor, "get_docker_stats", return_value=[]),
        patch.object(system_monitor, "get_queue_stats", return_value=[]),
        patch.object(system_monitor, "check_neo4j_status", return_value="neo4j ok"),
        patch.object(system_monitor, "check_postgres_status", return_value="pg ok"),
        patch.object(system_monitor.subprocess, "run", side_effect=subprocess.CalledProcessError(1, ["docker"], stderr=_NO_PROJECT)),
    ):
        assert system_monitor.monitor_system() == 1

    captured = capsys.readouterr()
    assert captured.out.count("could not read logs: no configuration file provided: not found") == 6
    assert "No recent errors found" not in captured.out
    assert captured.err == "Error: could not observe logs of 6 of 6 services\n"


@pytest.mark.parametrize(("status", "code"), [(0, 0), (1, 1)])
def test_main_exits_with_the_monitor_status(status: int, code: int, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.argv", ["groovemap-system-monitor"])
    with patch.object(system_monitor, "monitor_system", return_value=status), pytest.raises(SystemExit) as exit_info:
        system_monitor.main()
    assert exit_info.value.code == code


def test_monitor_system_empty_queue_list_is_not_a_fetch_failure(capsys) -> None:
    """An empty successful queue response must remain distinct from a fetch failure.

    A successful HTTP 200 with no queues declared yet must not print the same
    "Unable to fetch queue data" message as a genuine RequestException (None).
    """
    with (
        patch.object(system_monitor, "get_docker_stats", return_value=[]),
        patch.object(system_monitor, "get_queue_stats", return_value=[]),
        patch.object(system_monitor, "check_neo4j_status", return_value="neo4j ok"),
        patch.object(system_monitor, "check_postgres_status", return_value="pg ok"),
        patch.object(system_monitor, "get_service_logs", return_value=""),
    ):
        assert system_monitor.monitor_system() == 0

    out = capsys.readouterr().out
    assert "Unable to fetch queue data" not in out
    assert "No queues declared yet" in out


def test_monitor_system_scans_split_extractor_services() -> None:
    """Repository contract: the error scan uses both split extractor services."""
    seen: list[str] = []

    def record(service: str, _lines: int = 20) -> str:
        seen.append(service)
        return ""

    with (
        patch.object(system_monitor, "get_docker_stats", return_value=[]),
        patch.object(system_monitor, "get_queue_stats", return_value=[]),
        patch.object(system_monitor, "check_neo4j_status", return_value=""),
        patch.object(system_monitor, "check_postgres_status", return_value=""),
        patch.object(system_monitor, "get_service_logs", side_effect=record),
    ):
        system_monitor.monitor_system()

    assert "extractor-discogs" in seen
    assert "extractor-musicbrainz" in seen
    assert "extractor" not in seen


# --------------------------------------------------------------------------- #
# Docker CLI missing
# --------------------------------------------------------------------------- #
def test_monitor_system_reports_missing_docker_and_continues(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("PATH", "")  # no docker binary can be found
    queue_stats = [{"name": "q", "messages": 3, "messages_ready": 3, "messages_unacknowledged": 0}]
    with patch.object(system_monitor, "get_queue_stats", return_value=queue_stats) as get_queues:
        assert system_monitor.monitor_system() == 1
    get_queues.assert_called_once()
    captured = capsys.readouterr()
    assert captured.err == "Error: could not observe containers, Neo4j, PostgreSQL, logs of 6 of 6 services\n"
    out = captured.out
    assert out.count("Docker unavailable: Docker CLI not found on PATH") == 4
    assert "Total messages: 3" in out  # the non-Docker check still ran
    assert "Traceback" not in out
    assert out.rstrip().endswith("=" * 80)  # ran to completion


def test_monitor_system_masks_credentials_in_recent_error_excerpts(capsys) -> None:
    logs = "x - ERROR - Cannot reach bolt://neo4j:FAKE-log-pw@db:7687"
    with (
        patch.object(system_monitor, "get_docker_stats", return_value=[]),
        patch.object(system_monitor, "get_queue_stats", return_value=[]),
        patch.object(system_monitor, "check_neo4j_status", return_value="neo4j ok"),
        patch.object(system_monitor, "check_postgres_status", return_value="pg ok"),
        patch.object(system_monitor, "get_service_logs", return_value=logs),
    ):
        system_monitor.monitor_system()

    out = capsys.readouterr().out
    assert "FAKE-log-pw" not in out
    assert "bolt://neo4j:***@db:7687" in out


def test_check_neo4j_status_unreadable_password_file_is_an_observation_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NEO4J_PASSWORD", raising=False)
    monkeypatch.setenv("NEO4J_PASSWORD_FILE", "/run/secrets/example-neo4j-password")
    with pytest.raises(ObservationError, match="Cannot read secret file for NEO4J_PASSWORD"):
        system_monitor.check_neo4j_status()


def test_monitor_system_carries_on_past_an_unreadable_password_file(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("NEO4J_PASSWORD_FILE", "/run/secrets/example-neo4j-password")
    with (
        patch.object(system_monitor, "get_docker_stats", return_value=[]),
        patch.object(system_monitor, "get_queue_stats", return_value=[]),
        patch.object(system_monitor, "check_postgres_status", return_value="pg ok"),
        patch.object(system_monitor, "get_service_logs", return_value=""),
    ):
        assert system_monitor.monitor_system() == 1
    out = capsys.readouterr().out
    assert "Cannot read secret file for NEO4J_PASSWORD" in out
    assert "pg ok" in out


# --------------------------------------------------------------------------- #
# Deployment names come from the environment, not from the reference deployment
# --------------------------------------------------------------------------- #
def _exec_target(argv: list[str]) -> str:
    """The container a ``docker exec [-e NAME]... <container> ...`` invocation targets."""
    assert argv[:2] == ["docker", "exec"]
    rest = argv[2:]
    while rest[0] == "-e":
        rest = rest[2:]
    return rest[0]


def test_check_neo4j_status_uses_neo4j_container(monkeypatch: pytest.MonkeyPatch) -> None:
    """The evidence: Neo4j was only found in a container named exactly groovemap-neo4j."""
    monkeypatch.setenv("NEO4J_CONTAINER", "deployment-neo4j-1")
    labels = _completed('label\n"Release"\n')
    counts = _completed('label, count\n"Release", 5\n')
    with patch.object(system_monitor.subprocess, "run", side_effect=[labels, counts]) as run:
        system_monitor.check_neo4j_status()
    assert [_exec_target(call.args[0]) for call in run.call_args_list] == ["deployment-neo4j-1", "deployment-neo4j-1"]


def test_check_postgres_status_uses_postgres_container(monkeypatch: pytest.MonkeyPatch) -> None:
    """The evidence: the Postgres section only worked once a container was named groovemap-postgres."""
    monkeypatch.setenv("POSTGRES_CONTAINER", "deployment-postgres-1")
    with patch.object(system_monitor.subprocess, "run", return_value=_completed("relname | size")) as run:
        assert system_monitor.check_postgres_status() == "relname | size"
    assert _exec_target(run.call_args.args[0]) == "deployment-postgres-1"


def test_database_containers_default_to_the_reference_deployment() -> None:
    with patch.object(system_monitor.subprocess, "run", return_value=_completed("label\n")) as run:
        system_monitor.check_neo4j_status()
        system_monitor.check_postgres_status()
    assert [_exec_target(call.args[0]) for call in run.call_args_list] == ["groovemap-neo4j", "groovemap-postgres"]


@pytest.mark.parametrize(("variable", "check"), [("NEO4J_CONTAINER", "check_neo4j_status"), ("POSTGRES_CONTAINER", "check_postgres_status")])
def test_an_invalid_container_name_is_that_sections_failure(variable: str, check: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(variable, "--privileged")
    with (
        patch.object(system_monitor.subprocess, "run") as run,
        pytest.raises(
            ObservationError,
            match=rf"^{variable} has an invalid Docker name: it\ must\ start\ with\ a\ letter\ or\ digit\ and\ hold\ only\ letters,\ digits,\ '_',\ '\.'\ and\ '\-'$",
        ),
    ):
        getattr(system_monitor, check)()
    run.assert_not_called()


@contextmanager
def _healthy_sections() -> Iterator[None]:
    """Every section but the service logs observes successfully."""
    with (
        patch.object(system_monitor, "get_docker_stats", return_value=[]),
        patch.object(system_monitor, "get_queue_stats", return_value=[]),
        patch.object(system_monitor, "check_neo4j_status", return_value="neo4j ok"),
        patch.object(system_monitor, "check_postgres_status", return_value="pg ok"),
    ):
        yield


def test_monitor_system_reads_the_logs_of_groovemap_services(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """The evidence: the six service names were a literal list."""
    monkeypatch.setenv("GROOVEMAP_SERVICES", "ingest-discogs, graph-writer")
    with (
        _healthy_sections(),
        patch.object(system_monitor.subprocess, "run", side_effect=subprocess.CalledProcessError(1, ["docker"], stderr=_NO_PROJECT)) as run,
    ):
        assert system_monitor.monitor_system() == 1

    assert [call.args[0][:4] for call in run.call_args_list] == [
        ["docker", "compose", "logs", "ingest-discogs"],
        ["docker", "compose", "logs", "graph-writer"],
    ]
    captured = capsys.readouterr()
    assert "ingest-discogs: could not read logs" in captured.out
    assert captured.err == "Error: could not observe logs of 2 of 2 services\n"


def test_monitor_system_reports_an_invalid_service_list_as_unobserved(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("GROOVEMAP_SERVICES", "graphinator,--since=999m")
    with _healthy_sections(), patch.object(system_monitor, "get_service_logs") as logs:
        assert system_monitor.monitor_system() == 1

    logs.assert_not_called()
    captured = capsys.readouterr()
    assert (
        "Unable to read service logs: GROOVEMAP_SERVICES has an invalid Docker name: it must start with a letter or digit and hold only letters, digits, '_', '.' and '-'"
        in captured.out
    )
    assert "No recent errors found" not in captured.out
    assert captured.err == "Error: could not observe service logs\n"


@pytest.fixture(autouse=True)
def _every_service_runs() -> Iterator[None]:
    """These tests are about the sections; the no-container case is in test_unobserved_and_interrupts."""

    class Running(dict):
        def get(self, key, default=None):  # type: ignore[override]  # noqa: ARG002
            return "running"

        def __contains__(self, key: object) -> bool:
            return True

    with (
        patch.object(system_monitor._services, "service_states", return_value=Running()),
        patch.object(system_monitor._services, "enabled_services", return_value=None),
    ):
        yield
