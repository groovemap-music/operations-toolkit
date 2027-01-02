"""Shared argument-parser construction so every installed command has the same `--help`/`--version`."""

from __future__ import annotations

import argparse
import functools
import sys
from importlib.metadata import PackageNotFoundError, version
from typing import TYPE_CHECKING


if TYPE_CHECKING:
    from collections.abc import Callable

INTERRUPTED = 130  # 128 + SIGINT, the shell's convention for a command ended with Ctrl+C


DISTRIBUTION = "groovemap-operations-toolkit"


def package_version() -> str:
    try:
        return version(DISTRIBUTION)
    except PackageNotFoundError:  # running from a source tree that was never installed
        return "unknown"


CONFIGURATION_EPILOG = "Configuration: environment variables, listed in docs/configuration.md."


def build_parser(prog: str, description: str, epilog: str = CONFIGURATION_EPILOG) -> argparse.ArgumentParser:
    """One parser per command, named after the installed command rather than its module file.

    Every ``--help`` ends by pointing at the configuration page, because the settings are environment variables.
    """
    parser = argparse.ArgumentParser(prog=prog, description=description, epilog=epilog)
    parser.add_argument("--version", action="version", version=f"{prog} {package_version()}")
    return parser


def bounded_int(maximum: int) -> Callable[[str], int]:
    """An argparse ``type`` accepting whole numbers from 1 to ``maximum``.

    Zero or a negative count, interval or window would spin or crash the command, and a huge one
    overflows ``time.sleep`` or the duration Docker parses, so both ends are rejected while the
    arguments are parsed: argparse then prints a one-line error and exits 2 before anything runs.
    """

    def parse(text: str) -> int:
        try:
            value = int(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"invalid integer: {text!r}") from None
        if value < 1:
            raise argparse.ArgumentTypeError(f"must be at least 1, got {value}")
        if value > maximum:
            raise argparse.ArgumentTypeError(f"must be at most {maximum}, got {value}")
        return value

    return parse


def interruptible[**P](main: Callable[P, None]) -> Callable[P, None]:
    """End a command that waits quietly on Ctrl+C: one stderr line, exit status 130, no traceback."""

    @functools.wraps(main)
    def run(*args: P.args, **kwargs: P.kwargs) -> None:
        try:
            main(*args, **kwargs)
        except KeyboardInterrupt:
            print("\nInterrupted.", file=sys.stderr)
            sys.exit(INTERRUPTED)

    return run
