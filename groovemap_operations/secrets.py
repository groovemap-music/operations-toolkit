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

# Every pattern below is linear-time on hostile input: no pattern starts with an unbounded
# prefix such as `[\w-]*` (text before a match is kept anyway), and every quoted-value
# alternative consumes to the end of its line when unterminated, so it never fails late.
_KEY_WORDS = (
    r"password|passwd|pwd|passphrase|(?<![A-Za-z])pass|token|secret|[_-]auth"
    r"|(?:api|access|private|secret|auth|signing|encryption|master|client|ssh)[_-]?key"
)
_QUOTED = (
    r'(?:"""[\s\S]*?(?:"""|\Z)'
    r"|'''[\s\S]*?(?:'''|\Z)"
    r'|[bBrRuUfF]{0,2}"(?:[^"\\\n]|\\.)*(?:"|(?=\n)|\Z)'
    r"|[bBrRuUfF]{0,2}'(?:[^'\\\n]|\\.)*(?:'|(?=\n)|\Z)"
    r"""|\\["'][^\n]*?(?:\\["']|(?=\n)|\Z))"""
)
_KEY_END = r"""(?:\\?["'])?\s*"""

# Userinfo runs to the last "@" before the path, so a password holding "@" is masked whole.
# An unencoded "/" in a password is not valid in a URL and is not handled.
_URL_USERINFO = re.compile(r"([A-Za-z][A-Za-z0-9+.-]{0,30}://)([^\s/]+)@")
# Whole header value, whatever the scheme (Bearer, ApiKey, Discogs, OAuth, cookies ...).
_HEADER = re.compile(rf"""(?i)((?:authorization|cookie)(?:\\?["'])?\s*[:=]\s*)(?:{_QUOTED}|[^\n}}]+)""")
_JWT = re.compile(r"(?<![\w-])eyJ[\w-]+\.[\w-]+\.[\w-]*")
_BEARER_BASIC = re.compile(r"(?i)\b(?:bearer|basic)\s+(?=[^\s]*[\d=+/._-])[A-Za-z0-9._~+/=-]{8,}")
_FLAG = re.compile(rf"(?i)(--[\w-]{{0,40}}(?:{_KEY_WORDS})\s+)(?!-)\S+")
_QUOTED_PASS = re.compile(r"""(?i)((?<![A-Za-z])pass(?:word|wd)?\s+)(?:"[^"]*"|'[^']*')""")
# Env-style names followed by a space (`PGPASSWORD value`), but not by a separator.
_SPACED_ENV = re.compile(r"(?<=[A-Z0-9_])((?:PASSWORD|PASSWD|PASSPHRASE|SECRET|TOKEN)[ \t]+)(?![=:\s])[^\s,;]+")
# `name=value` / `name => value` mask one value, up to whitespace, & or ;, or a comma that
# separates pairs (a comma followed by a space or `name=`).
_SECRET_EQUALS = re.compile(rf"""(?i)((?:{_KEY_WORDS}){_KEY_END}(?:=>|:=|=)\s*)(?:{_QUOTED}|(?:[^\s&;,"']|,(?!\s|[\w-]+=))+)""")
# `name: value` masks to the next delimiter, since a spaced password has no clear edge.
_SECRET_COLON = re.compile(rf"""(?i)((?:{_KEY_WORDS}){_KEY_END}:(?![=>])\s*)(?:{_QUOTED}|(?:[^\n;&,"']|,(?!\s|[\w-]+=))+)""")


def _mask_url(match: re.Match[str]) -> str:
    user, colon, _ = match.group(2).partition(":")
    return f"{match.group(1)}{user}:{_MASK}@" if colon else f"{match.group(1)}{_MASK}@"


def redact_secrets(text: str) -> str:
    """Mask credentials in log text. Best effort: see docs/security.md for what it covers."""
    text = _URL_USERINFO.sub(_mask_url, text)
    text = _HEADER.sub(rf"\1{_MASK}", text)
    text = _JWT.sub(_MASK, text)
    text = _BEARER_BASIC.sub(_MASK, text)
    text = _FLAG.sub(rf"\1{_MASK}", text)
    text = _QUOTED_PASS.sub(rf"\1{_MASK}", text)
    text = _SECRET_EQUALS.sub(rf"\1{_MASK}", text)
    text = _SECRET_COLON.sub(rf"\1{_MASK}", text)
    return _SPACED_ENV.sub(rf"\1{_MASK}", text)
