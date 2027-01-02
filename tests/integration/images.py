"""The images the integration suite starts, read from ``compose.yml`` (the file Dependabot watches)."""

from __future__ import annotations

import re
from pathlib import Path


COMPOSE_FILE = Path(__file__).resolve().parent / "compose.yml"


def image_for(service: str, compose_file: Path = COMPOSE_FILE) -> str:
    """Return the ``image:`` value of one service in a compose file."""
    text = compose_file.read_text()
    match = re.search(rf"^  {re.escape(service)}:\n(?:    .*\n|\n)*?    image: (\S+)\s*$", text, re.MULTILINE)
    if match is None:
        msg = f"no image for service {service!r} in {compose_file}"
        raise LookupError(msg)
    return match.group(1)
