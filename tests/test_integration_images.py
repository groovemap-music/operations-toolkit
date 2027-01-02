"""The integration suite's images come from the compose file that Dependabot watches."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

from tests.integration import images, test_real_broker


if TYPE_CHECKING:
    import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_the_broker_test_uses_the_image_in_the_watched_compose_file(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GROOVEMAP_RABBITMQ_TEST_IMAGE", raising=False)
    assert images.image_for("rabbitmq") == test_real_broker.PINNED_IMAGE


def test_a_different_image_in_the_compose_file_is_noticed(tmp_path: Path) -> None:
    other = tmp_path / "compose.yml"
    other.write_text(images.COMPOSE_FILE.read_text().replace("rabbitmq:4-management", "rabbitmq:3-management"))
    assert images.image_for("rabbitmq", other) != test_real_broker.PINNED_IMAGE


def test_every_image_the_suite_starts_is_in_the_compose_file() -> None:
    sources = "".join(path.read_text() for path in (ROOT / "tests/integration").glob("test_*.py"))
    assert set(re.findall(r'image_for\("([a-z0-9-]+)"\)', sources)) <= {"rabbitmq", "neo4j"}
    assert "sha256:" not in sources, "an image digest belongs in tests/integration/compose.yml"
    for service in ("rabbitmq", "neo4j"):
        assert images.image_for(service)


def test_dependabot_watches_the_directory_of_the_compose_file() -> None:
    config = (ROOT / ".github/dependabot.yml").read_text()
    block = re.search(r"- package-ecosystem: docker-compose\n((?:    .*\n)+)", config)
    assert block is not None, "dependabot.yml has no docker-compose entry"
    assert re.search(r"directory: /tests/integration\s*$", block.group(1), re.MULTILINE)
    assert images.COMPOSE_FILE == ROOT / "tests/integration/compose.yml"
