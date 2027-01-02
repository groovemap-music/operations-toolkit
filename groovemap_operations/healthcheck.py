#!/usr/bin/env python3

import itertools
import os
import sys
from pathlib import Path

import psutil

from groovemap_operations._cli import build_parser, interruptible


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


def _match_reason(name: str, proc_name: str, cmdline: list[str], substring: bool) -> str | None:
    """Say how ``name`` matches one process, or return None when it does not.

    Default (exact) matching accepts only identifiers a service actually runs as:
    the executable (basename of argv[0], or the process name), the script run by
    an interpreter (basename of argv[1], which covers console-script paths), or
    the module after ``-m``. Operands of other programs, such as
    ``tail -f graphinator.log`` or ``vim graphinator.py``, never match.
    ``substring`` restores the old behaviour: NAME anywhere in any argument.
    """
    if substring:
        # Report the position, never the argument itself: command lines can carry secrets.
        for index, arg in enumerate(cmdline):
            if name in arg:
                return f"argument {index} of {Path(cmdline[0]).name!r} contains {name!r}"
        return None
    if cmdline and Path(cmdline[0]).name == name:
        return f"executable {Path(cmdline[0]).name!r}"
    if proc_name == name:
        return f"process name {proc_name!r}"
    if len(cmdline) > 1 and not cmdline[1].startswith("-") and Path(cmdline[1]).name == name:
        return f"script {Path(cmdline[1]).name!r}"
    for flag, module in itertools.pairwise(cmdline):
        if flag == "-m" and module == name:
            return f"module {module!r}"
    return None


def check_process(process_name: str, *, substring: bool = False) -> str | None:
    """Find a process (other than this healthcheck and its ancestors) matching ``process_name``.

    Returns a one-line description of the match (pid and what matched), or None.
    """
    excluded_pids = _excluded_pids()
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            pid = proc.info.get("pid")
            if pid in excluded_pids:
                continue
            cmdline = proc.info.get("cmdline") or []
            reason = _match_reason(process_name, proc.info.get("name") or "", cmdline, substring)
            if reason:
                return f"pid {pid}: {reason}"
        except psutil.NoSuchProcess, psutil.AccessDenied:
            pass
    return None


@interruptible
def main() -> None:
    parser = build_parser(
        "groovemap-healthcheck",
        "Exit 0 when a process named PROCESS_NAME is running, else 1. Matches the executable name, "
        "script, or `-m` module exactly; nothing is ever signalled.",
    )
    parser.add_argument("process_name", help="executable, script or `python -m` module name to look for")
    parser.add_argument("--substring", action="store_true", help="match PROCESS_NAME anywhere in any command-line argument (loose)")
    args = parser.parse_args()

    found = check_process(args.process_name, substring=args.substring)
    if found:
        print(f"healthy: {args.process_name!r} matched {found}")
        sys.exit(0)
    mode = "substring of any argument" if args.substring else "executable, script or -m module name"
    print(f"unhealthy: no process matched {args.process_name!r} ({mode})", file=sys.stderr)
    sys.exit(1)


if __name__ == "__main__":
    main()
