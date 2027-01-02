"""One definition of an error line, shared by check-errors and system-monitor (finding F7)."""

from __future__ import annotations

import json

import pytest

from groovemap_operations import _logscan


@pytest.mark.parametrize(
    "line",
    [
        # structlog JSON with a level field, with and without the Compose prefix
        json.dumps({"event": "db write failed", "level": "error", "timestamp": "2027-01-01T00:00:00Z"}),
        "graphinator  | " + json.dumps({"event": "boom", "level": "critical"}),
        json.dumps({"event": "boom", "log_level": "ERROR"}),
        # the emoji console format the services print
        "2027-01-01 00:00:00,000 - graphinator - ERROR - ❌ Failed to process message: 'id'",
        "2027-01-01 00:00:00 [error    ] ❌ could not connect",
        "tableinator  | ❌ Worker crashed",
        # PostgreSQL
        '2027-01-01 00:00:00.000 UTC [41] ERROR:  relation "x" does not exist',
        '2027-01-01 00:00:00.000 UTC [41] FATAL:  password authentication failed for user "u"',
        "2027-01-01 00:00:00.000 UTC [1] PANIC:  could not write to file",
        # Neo4j
        "2027-01-01 00:00:00.000+0000 ERROR Failed to start the database",
        # RabbitMQ
        "2027-01-01 00:00:00.000000+00:00 [error] <0.321.0> Channel error on connection",
        "2027-01-01 00:00:00.000000+00:00 [critical] <0.1.0> out of memory",
        # tracebacks and exceptions
        "Traceback (most recent call last):",
        "builtins.KeyError: 'id' raised Exception",
        'level=error msg="boom"',
    ],
)
def test_real_error_lines_are_errors(line: str) -> None:
    assert _logscan.is_error_line(line)


@pytest.mark.parametrize(
    "line",
    [
        "INFO - Retry summary: 0 Failed, 500 OK",
        "INFO - MIRROR_ERRORS=0 all good",
        "INFO - errors=0",
        "INFO - no error occurred",
        json.dumps({"event": "Retry summary: 0 Failed, 500 OK", "level": "info"}),
        json.dumps({"event": "handled an Exception and ERROR recovered", "level": "info"}),
        json.dumps({"event": "x", "level": "warning", "errors": 0}),
        "2027-01-01 00:00:00.000 UTC [1] LOG:  checkpoint complete",
        "2027-01-01 00:00:00.000 UTC [1] LOG:  database system is ready to accept connections",
        "2027-01-01 00:00:00.000000+00:00 [info] <0.1.0> Server startup complete",
        "2027-01-01 00:00:00.000000+00:00 [warning] <0.1.0> low disk",
        "2027-01-01 00:00:00.000+0000 INFO Started.",
        "INFO - 0 Exceptions, 0 Tracebacks",
        "",
    ],
)
def test_benign_lines_are_not_errors(line: str) -> None:
    assert not _logscan.is_error_line(line)


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("{not json ERROR", True),  # broken JSON is judged as text
        ("[1, 2, 3] ok", False),
        ('{"event": "x"}', False),  # JSON with no level is judged as text
        ('{"event": "Traceback (most recent call last):"}', True),
        ("[1, 2]", False),  # valid JSON that is not an object
    ],
)
def test_json_edge_cases(line: str, expected: bool) -> None:
    assert _logscan.is_error_line(line) is expected
