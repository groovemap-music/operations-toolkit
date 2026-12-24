"""Protect the wheel's shape: one uniquely named import package and bounded runtime dependencies."""

import tomllib
from pathlib import Path

from packaging.requirements import Requirement


REPOSITORY = Path(__file__).resolve().parents[1]
PYPROJECT = tomllib.loads((REPOSITORY / "pyproject.toml").read_text())


def test_wheel_ships_only_the_groovemap_operations_package() -> None:
    assert PYPROJECT["tool"]["hatch"]["build"]["targets"]["wheel"]["packages"] == ["groovemap_operations"]
    assert not (REPOSITORY / "utilities").exists()
    assert (REPOSITORY / "groovemap_operations" / "__init__.py").is_file()


def test_every_console_script_targets_the_groovemap_operations_package() -> None:
    targets = PYPROJECT["project"]["scripts"].values()
    assert targets
    assert all(target.startswith("groovemap_operations.") for target in targets)


def test_every_runtime_dependency_has_an_upper_bound_and_pika_is_pinned_to_its_minor() -> None:
    requirements = {r.name: r for r in map(Requirement, PYPROJECT["project"]["dependencies"])}
    for requirement in requirements.values():
        assert any(spec.operator in {"<", "<=", "~=", "=="} for spec in requirement.specifier), requirement
    assert "1.5.0" in requirements["pika"].specifier
    assert "1.6.0" not in requirements["pika"].specifier
