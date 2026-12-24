"""Verify that every groovemap-music/automation workflow pin is the release its comment names.

A caller pins the shared automation as ``@<40 lowercase hex> # vX.Y.Z``. Dependabot moves such a
pin release by release, but nothing else ties the SHA to the tag in the comment. This script:

* parses every workflow under ``.github/workflows`` and fails closed on anything that could hide
  or blur an automation reference from line matching (offline, ``--offline``);
* asks the automation repository's own refs, with ``git ls-remote``, which commit the tag peels
  to and requires it to equal the pinned SHA. The SHA itself is never resolved, because that
  would also resolve commits that only exist in forks of the repository.

It uses only the standard library and runs on any Python 3.10+ (the CI runner's python3), on
macOS and Linux, without setup actions.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


AUTOMATION_URL = "https://github.com/groovemap-music/automation.git"
AUTOMATION_NAME = "groovemap-music/automation"
DEFAULT_WORKFLOWS = Path(".github/workflows")

# Exactly the accepted reference line; whitespace is matched with [ \t], never \s.
PIN_LINE = re.compile(
    r"^[ \t]*(?:-[ \t]+)?uses:[ \t]+groovemap-music/automation/\.github/workflows/(?P<file>[A-Za-z0-9._-]+\.ya?ml)@(?P<sha>[0-9a-f]{40}) # (?P<tag>v[0-9]+\.[0-9]+\.[0-9]+)$"
)
# Any `uses` key, quoted or not, wherever it appears on a line (including inside flow mappings).
USES_KEY = re.compile(r"""uses["']?[ \t]*:""", re.IGNORECASE)
# A plain, block-style `uses:` entry whose value starts with an ordinary character.
PLAIN_USES = re.compile(r"""^[ \t]*(?:-[ \t]+)?uses:[ \t]+[^ \t"'\[\]{}&*!|>%@`,#?:\-]""")
# Characters YAML treats as line breaks, other than \n and \r, which are handled separately.
EXOTIC_BREAKS = ("\x85", "\u2028", "\u2029", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e")
LS_REMOTE_LINE = re.compile(r"^(?P<sha>[0-9a-f]{40})\t(?P<ref>[^\t]+)$")
TAG = re.compile(r"^v[0-9]+\.[0-9]+\.[0-9]+$")


class PinError(Exception):
    """Raised when a pin is malformed, unverifiable, or not the release it names."""


@dataclass(frozen=True)
class Pin:
    """One automation reference: the workflow that carries it and what it pins."""

    source: str
    line: int
    workflow: str
    sha: str
    tag: str


def parse_workflow_text(source: str, data: bytes) -> list[Pin]:
    """Return the automation pins in one workflow file, or raise PinError."""
    if b"\\" in data:
        raise PinError(f"{source}: backslashes are not allowed in workflow files")
    if re.search(rb"\r(?!\n)", data):
        raise PinError(f"{source}: bare carriage returns are not allowed in workflow files")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise PinError(f"{source}: workflow files must be UTF-8") from error
    if "\x00" in text or any(char in text for char in EXOTIC_BREAKS):
        raise PinError(f"{source}: control characters and Unicode line breaks are not allowed")

    pins: list[Pin] = []
    for number, raw in enumerate(text.split("\n"), start=1):
        line = raw[:-1] if raw.endswith("\r") else raw
        names_automation = AUTOMATION_NAME in line.lower()
        if USES_KEY.search(line) and not PLAIN_USES.match(line):
            raise PinError(f"{source}:{number}: quoted, flow, anchored or empty uses: syntax is not allowed")
        if not names_automation:
            continue
        match = PIN_LINE.match(line)
        if match is None:
            raise PinError(
                f"{source}:{number}: automation reference must be exactly 'uses: {AUTOMATION_NAME}/.github/workflows/<file>@<40 lowercase hex> # vX.Y.Z'"
            )
        pins.append(Pin(source, number, match["file"], match["sha"], match["tag"]))
    return pins


def parse_workflows(directory: Path) -> list[Pin]:
    """Return every automation pin under a workflows directory; at least one is required."""
    files = sorted(path for path in directory.iterdir() if path.is_file() and path.suffix.lower() in {".yml", ".yaml"})
    pins = [pin for path in files for pin in parse_workflow_text(path.as_posix(), path.read_bytes())]
    if not pins:
        raise PinError(f"{directory}: no {AUTOMATION_NAME} pin found")
    return pins


def peeled_commit(tag: str, output: str) -> str:
    """Return the commit a tag peels to, from `git ls-remote <url> refs/tags/<tag> refs/tags/<tag>^{}` output."""
    direct = f"refs/tags/{tag}"
    found: dict[str, str] = {}
    for line in output.splitlines():
        match = LS_REMOTE_LINE.match(line)
        if match is None or match["ref"] not in {direct, f"{direct}^{{}}"}:
            raise PinError(f"unexpected ls-remote output for {tag}: {line!r}")
        found[match["ref"]] = match["sha"]
    peeled = found.get(f"{direct}^{{}}") or found.get(direct)
    if peeled is None:
        raise PinError(f"tag {tag} does not exist in {AUTOMATION_NAME}")
    return peeled


def verify_pin(pin: Pin, output: str) -> None:
    """Require the pinned SHA to be the commit the tag named in its comment peels to."""
    peeled = peeled_commit(pin.tag, output)
    if peeled != pin.sha:
        raise PinError(f"{pin.source}:{pin.line}: {pin.tag} peels to {peeled}, not the pinned {pin.sha}")


def ls_remote(tag: str) -> str:
    """Read the automation repository's own refs for one tag, annotated and peeled."""
    if not TAG.match(tag):
        raise PinError(f"refusing to query a malformed tag: {tag!r}")
    result = subprocess.run(  # noqa: S603
        ["git", "ls-remote", AUTOMATION_URL, f"refs/tags/{tag}", f"refs/tags/{tag}^{{}}"],  # noqa: S607
        capture_output=True,
        check=False,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        text=True,
        timeout=120,
    )
    if result.returncode != 0:
        raise PinError(f"git ls-remote failed for {tag}: {result.stderr.strip()}")
    return result.stdout


def verify_pins(pins: list[Pin]) -> None:
    """Verify every distinct tag once against the automation repository."""
    outputs: dict[str, str] = {}
    for pin in pins:
        if pin.tag not in outputs:
            outputs[pin.tag] = ls_remote(pin.tag)
        verify_pin(pin, outputs[pin.tag])


def pin_for(pins: list[Pin], workflow: str) -> str:
    """Return the single SHA that every reference to one reusable workflow pins."""
    shas = {pin.sha for pin in pins if pin.workflow == workflow}
    if len(shas) != 1:
        raise PinError(f"{workflow} must be pinned to exactly one commit, found {len(shas)}")
    return shas.pop()


def main(argv: list[str] | None = None) -> int:
    """Parse and, unless --offline, verify the pins; optionally print one workflow's SHA."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--workflows", type=Path, default=DEFAULT_WORKFLOWS)
    parser.add_argument("--offline", action="store_true", help="check pin syntax only; contact nothing")
    parser.add_argument("--print", dest="workflow", help="print the pinned SHA of this reusable workflow file")
    args = parser.parse_args(argv)
    try:
        pins = parse_workflows(args.workflows)
        if not args.offline:
            verify_pins(pins)
        if args.workflow:
            print(pin_for(pins, args.workflow))
    except PinError as error:
        print(f"ERROR {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
