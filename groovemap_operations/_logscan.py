"""The one definition of an error line in service logs, shared by check-errors and system-monitor.

The services and their databases write several formats: structlog JSON with a ``level`` field,
a console format with a level word and emoji, PostgreSQL (``ERROR:``, ``FATAL:``), Neo4j
(``ERROR``) and RabbitMQ (``[error]``). A line counts as an error only when it carries an
error *level* or is a traceback or failed-message report; the word "error" or "Failed" inside
an informational line (``errors=0``, ``0 Failed, 500 OK``, ``MIRROR_ERRORS=0``) does not.
"""

from __future__ import annotations

import json
import re


COMPOSE_PREFIX = re.compile(r"^[\w.-]+\s*\|\s*")

_JSON_LEVEL_KEYS = ("level", "log_level", "levelname", "severity")
_ERROR_LEVELS = frozenset({"error", "critical", "fatal", "panic", "alert", "emergency", "exception"})

# Upper-case level words (console, PostgreSQL, Neo4j). Not part of a longer word and not a
# `NAME=value` setting such as MIRROR_ERRORS=0 or ERROR=0.
_LEVEL_WORD = re.compile(r"(?<![\w=])(?:ERROR|CRITICAL|FATAL|PANIC)(?![\w=])")
# RabbitMQ / structlog console: `[error]`, `[error    ]`, and logfmt `level=error`.
_BRACKET_LEVEL = re.compile(r"\[\s*(?:error|critical|alert|emergency)\s*\]", re.IGNORECASE)
_LOGFMT_LEVEL = re.compile(r"\blevel=\"?(?:error|critical|fatal)\b", re.IGNORECASE)
_PLAIN = re.compile(r"❌|Failed to process|Traceback \(most recent call last\)|(?<![\w=])[A-Za-z_.]*Exception\b(?!=)")


def _json_level(text: str) -> str | None:
    """Return the level of a JSON log line, ``""`` for JSON without one, None when not a JSON object."""
    if not text.startswith("{"):
        return None
    try:
        record = json.loads(text)
    except ValueError:
        return None
    if not isinstance(record, dict):
        return None
    for key in _JSON_LEVEL_KEYS:
        value = record.get(key)
        if isinstance(value, str):
            return value.strip().lower()
    return ""


def is_error_line(line: str) -> bool:
    """Return True when a log line reports an error."""
    text = COMPOSE_PREFIX.sub("", line.strip(), count=1)
    level = _json_level(text)
    # A JSON line is judged by its level field alone; one without a level is judged as text.
    if level:
        return level in _ERROR_LEVELS
    return bool(_LEVEL_WORD.search(text) or _BRACKET_LEVEL.search(text) or _LOGFMT_LEVEL.search(text) or _PLAIN.search(text))
