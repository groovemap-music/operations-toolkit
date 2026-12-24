"""One decision for every command: may this output use emoji and terminal control codes?"""

from __future__ import annotations

import os
import sys


CLEAR_SCREEN = "\033[2J\033[H"
HIGHLIGHT = "\033[93m"
RESET = "\033[0m"


def is_interactive() -> bool:
    """True when stdout is a terminal and ``NO_COLOR`` is unset or empty (https://no-color.org)."""
    return sys.stdout.isatty() and not os.environ.get("NO_COLOR")


def mark(symbol: str) -> str:
    """The emoji ``symbol`` and a space for a terminal, and nothing when the output is piped or ``NO_COLOR`` is set."""
    return f"{symbol} " if is_interactive() else ""


def clear_screen() -> str:
    """The clear-screen code for a terminal, and nothing otherwise."""
    return CLEAR_SCREEN if is_interactive() else ""


def highlight(line: str) -> str:
    """``line`` in the warning colour for a terminal, and unchanged otherwise."""
    return f"{HIGHLIGHT}{line}{RESET}" if is_interactive() else line
