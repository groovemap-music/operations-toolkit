"""Shared argument-parser construction so every installed command has the same `--help`/`--version`."""

from __future__ import annotations

import argparse
from importlib.metadata import PackageNotFoundError, version
from typing import TYPE_CHECKING


if TYPE_CHECKING:
    from collections.abc import Callable


DISTRIBUTION = "groovemap-operations-toolkit"


def package_version() -> str:
    try:
        return version(DISTRIBUTION)
    except PackageNotFoundError:  # running from a source tree that was never installed
        return "unknown"


def build_parser(prog: str, description: str) -> argparse.ArgumentParser:
    """One parser per command, named after the installed command rather than its module file."""
    parser = argparse.ArgumentParser(prog=prog, description=description)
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
