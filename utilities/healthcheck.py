#!/usr/bin/env python3

import os
import sys

import psutil

from utilities._cli import build_parser


def _excluded_pids() -> set[int]:
    """PIDs that must never count as a match: this process and every ancestor.

    psutil.process_iter() enumerates the calling process itself, and this
    script's own cmdline is ``[..., "healthcheck.py", "<process_name>"]`` —
    argv[1] IS the search string, so without this exclusion check_process()
    always matches itself. Under `uv run` the parent chain is deeper than one
    hop (uv -> python), so every ancestor (not just the immediate parent) is
    excluded. This self-match failure remains covered by regression tests.
    """
    excluded = {os.getpid()}
    try:
        proc = psutil.Process(os.getpid())
        excluded.update(p.pid for p in proc.parents())
    except psutil.NoSuchProcess, psutil.AccessDenied:
        pass
    return excluded


def check_process(process_name: str) -> bool:
    """Check if a process (other than this healthcheck and its ancestors) is running."""
    excluded_pids = _excluded_pids()
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            if proc.info.get("pid") in excluded_pids:
                continue
            cmdline = proc.info.get("cmdline") or []
            if cmdline and any(process_name in arg for arg in cmdline):
                return True
        except psutil.NoSuchProcess, psutil.AccessDenied:
            pass
    return False


def main() -> None:
    parser = build_parser("groovemap-healthcheck", "Exit 0 when a process whose command line contains PROCESS_NAME is running, else 1.")
    parser.add_argument("process_name", help="text to look for in running processes' command lines")
    process_name = parser.parse_args().process_name

    if check_process(process_name):
        sys.exit(0)
    else:
        sys.exit(1)


if __name__ == "__main__":
    main()
