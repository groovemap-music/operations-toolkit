"""Shared argument-parser construction so every installed command has the same `--help`/`--version`."""

from __future__ import annotations

import argparse
from importlib.metadata import PackageNotFoundError, version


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


def positive_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid integer: {text!r}") from None
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be at least 1, got {value}")
    return value
