"""Read runtime secrets without coupling operator tools to service configuration."""

from __future__ import annotations

import re
from os import getenv
from pathlib import Path
from typing import overload


@overload
def get_secret(env_var: str, default: str) -> str: ...


@overload
def get_secret(env_var: str, default: None = None) -> str | None: ...


def get_secret(env_var: str, default: str | None = None) -> str | None:
    """Read `<VAR>_FILE` first, then `<VAR>`, without logging the value."""
    file_path = getenv(f"{env_var}_FILE")
    if file_path:
        try:
            return Path(file_path).read_text().strip()
        except OSError as exc:
            raise ValueError(f"Cannot read secret file for {env_var}: {file_path!r}") from exc
    return getenv(env_var) if default is None else getenv(env_var, default)


_MASK = "***"
_URL_CREDENTIALS = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*://[^\s/:@]*):[^\s@]+@")
_SECRET_PAIR = re.compile(
    r"""(?ix)
    ([\w-]*(?:password|passwd|pwd|token|secret|api[_-]?key)["']?\s*[=:]\s*)
    (?:"[^"]*"|'[^']*'|[^\s,;&"']+)
    """
)


def redact_secrets(text: str) -> str:
    """Mask `scheme://user:password@` credentials and `password=`/`token=` style pairs in log text."""
    text = _URL_CREDENTIALS.sub(rf"\1:{_MASK}@", text)
    return _SECRET_PAIR.sub(rf"\1{_MASK}", text)
