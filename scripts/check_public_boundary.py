"""Validate the documentation and synthetic-data boundary of the public toolkit.

Only files git tracks are read, so an untracked local note can neither fail nor satisfy a rule.
Every rule failure names the file and the rule it broke.
"""
# ruff: noqa: S603, S607

import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCANNED_EXTENSIONS = ("*.json", "*.md", "*.py", "*.toml")
AGENT_INSTRUCTIONS_FILE = "claude" + ".md"
PUBLIC_API_NAMES = {
    "CONSUMER_SOURCES",
    "CONTRACT_NAME",
    "CONTRACT_VERSION",
    "DISCOGS_DATA_TYPES",
    "MUSICBRAINZ_DATA_TYPES",
    "dead_letter_exchange_name",
    "dead_letter_queue_name",
    "entity_types",
    "exchange_name",
    "exchange_prefix",
    "get_secret",
    "queue_name",
}
PROHIBITED_PUBLIC_PATTERNS = {
    "absolute workstation path": re.compile(r"(?:/Users/|/home/)[A-Za-z0-9._-]+/"),
    "customer record identifier": re.compile(r"(?i)\bcustomer[_ -]?id\s*[:=]\s*[A-Za-z0-9-]+"),
    "incident evidence identifier": re.compile(r"(?i)\b(?:INC|SEV|CASE)-\d{3,}\b"),
    "internal hostname": re.compile(r"(?i)https?://[^\s)>]*(?:\.internal|\.corp|\.lan|\.local)(?::\d+)?"),
    "private IPv4 address": re.compile(r"https?://(?:10\.|192\.168\.|172\.(?:1[6-9]|2\d|3[01])\.)"),
    "private procedure path": re.compile(r"(?i)\brunbooks?/"),
    "repository planning path": re.compile(r"(?:\.planning/|docs/superpowers/|wt/bead/)"),
    "real credential assignment": re.compile(
        r"(?m)^\s*(?:export\s+)?[A-Z0-9_]*(?:PASSWORD|TOKEN|SECRET|API_KEY)[A-Z0-9_]*\s*=\s*"
        r"(?!/run/secrets/example-|\$\{|<)[^\s#]+"
    ),
}
PROHIBITED_DIAGRAM_FENCE = re.compile(r"```(?:plantuml|dot|graphviz|ascii)\b")


class BoundaryViolation(Exception):
    """One or more public-boundary rules failed; each line names a file and a rule."""


def tracked_files(root: Path, *pathspecs: str) -> list[Path]:
    """Return the files git tracks under ``root`` that match ``pathspecs`` and exist on disk."""
    try:
        listed = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--", *pathspecs], capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError) as error:
        raise BoundaryViolation(f"{root}: cannot list tracked files with git ls-files ({error})") from error
    return sorted(path for name in listed.split("\0") if name and (path := root / name).is_file())


def public_files(root: Path) -> list[Path]:
    """Return tracked artifacts intended to explain or configure the public toolkit."""
    named = (root / "README.md", root / "groovemap_operations/README.md")
    directories = (root / "docs", root / "examples")
    tracked = tracked_files(root, "README.md", "groovemap_operations/README.md", "docs/*.md", "examples/*")
    return [path for path in tracked if path in named or path.parent in directories]


def display(path: Path, root: Path = ROOT) -> str:
    """Return ``path`` relative to ``root`` when it lies inside it."""
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def find_prohibited_material(files: list[Path], root: Path = ROOT) -> list[str]:
    """Return public-file findings for common private or real-data patterns."""
    findings: list[str] = []
    for path in files:
        text = path.read_text()
        for description, pattern in PROHIBITED_PUBLIC_PATTERNS.items():
            if description == "repository planning path" and path.name == "history-rewrite-gate.md":
                continue
            if pattern.search(text):
                findings.append(f"{display(path, root)}: {description}")
    return findings


def validate_synthetic_environment(path: Path, root: Path = ROOT) -> list[str]:
    """Require reserved, non-secret values in the tracked environment example."""
    name = display(path, root)
    values = dict(line.split("=", 1) for line in path.read_text().splitlines() if line and not line.startswith("#"))
    findings = [
        f"{name}: {key} must be the reserved example value {expected!r}"
        for key, expected in (
            ("RABBITMQ_PROMETHEUS_URL", "https://rabbitmq-metrics.example.test"),
            ("RABBITMQ_HOST", "rabbitmq.example.test"),
            ("RABBITMQ_USERNAME", "observer"),
            ("NEO4J_USERNAME", "observer"),
            ("POSTGRES_USERNAME", "observer"),
            ("POSTGRES_DATABASE", "groovemap_example"),
        )
        if values.get(key) != expected
    ]
    findings += [
        f"{name}: {key} must point at a /run/secrets/example- file"
        for key in ("RABBITMQ_PASSWORD_FILE", "NEO4J_PASSWORD_FILE")
        if not values.get(key, "").startswith("/run/secrets/example-")
    ]
    findings += [f"{name}: {key} must not be set; use {key}_FILE" for key in ("RABBITMQ_PASSWORD", "NEO4J_PASSWORD") if key in values]
    return findings


def find_repository_violations(root: Path = ROOT) -> list[str]:
    """Return every command/API documentation, branding, diagram, and public-data finding."""
    findings: list[str] = []

    def require(condition: bool, path: str, rule: str) -> None:
        if not condition:
            findings.append(f"{path}: {rule}")

    def read(relative: str) -> str:
        return (root / relative).read_text()

    root_readme = read("README.md")
    command_reference = read("groovemap_operations/README.md")
    api_reference = read("docs/python-api.md")
    docs_index = read("docs/README.md")
    architecture = read("docs/architecture.md")
    extraction = read("docs/extraction.md")
    recipe_docs = "\n".join((root_readme, command_reference, read("docs/history-rewrite-gate.md")))

    with (root / "pyproject.toml").open("rb") as source:
        commands = set(tomllib.load(source)["project"]["scripts"])
    for command in sorted(commands):
        require(f"`{command}`" in root_readme, "README.md", f"must document console command `{command}`")
        require(f"`{command}" in command_reference, "groovemap_operations/README.md", f"must document console command `{command}`")
    for api_name in sorted(PUBLIC_API_NAMES):
        require(
            f"`{api_name}`" in api_reference or f"`{api_name}(" in api_reference, "docs/python-api.md", f"must document public API name `{api_name}`"
        )

    justfile = read("Justfile")
    recipes = set(re.findall(r"^([a-z][a-z0-9-]*)(?:\s[^:]*)?:", justfile, flags=re.MULTILINE)) - {"default", "set"}
    for recipe in sorted(recipes):
        require(
            f"`just {recipe}" in recipe_docs,
            "README.md, groovemap_operations/README.md or docs/history-rewrite-gate.md",
            f"must document Just recipe `just {recipe}`",
        )

    for source in ("discogs", "musicbrainz"):
        source_record = json.loads(read(f"contracts/catalog-events/v1/{source}/source.json"))
        require(source_record["producer_repository"] in extraction, "docs/extraction.md", f"must name the {source} producer repository")
        require(source_record["producer_commit"] in extraction, "docs/extraction.md", f"must name the pinned {source} producer commit")

    for identifier in (
        "groovemap-discogs-{entity}",
        "groovemap-discogs-{consumer}-{entity}",
        "groovemap-musicbrainz-{entity}",
        "groovemap-musicbrainz-{consumer}-{entity}",
    ):
        require(f"`{identifier}`" in api_reference, "docs/python-api.md", f"must document AMQP identifier `{identifier}`")

    for document in (
        "architecture.md",
        "configuration.md",
        "python-api.md",
        "security.md",
        "extraction.md",
        "release-compliance.md",
        "history-rewrite-gate.md",
    ):
        require(f"({document})" in docs_index, "docs/README.md", f"must link ({document})")
    require("```mermaid" in architecture, "docs/architecture.md", "must contain a mermaid diagram")

    public = public_files(root)
    public_text = {display(path, root): path.read_text() for path in public}
    for name, text in public_text.items():
        require(not PROHIBITED_DIAGRAM_FENCE.search(text), name, "diagrams must be mermaid, not plantuml/dot/graphviz/ascii")
        for fragment in ("groovemap-music/catalog-ingestion", "`catalog-ingestion`", "[catalog-ingestion]"):
            require(fragment not in text, name, f"must not name the retired {fragment!r}")
    operator_docs = "\n".join(public_text.values())
    for producer in ("discogs-ingestion", "musicbrainz-ingestion"):
        require(
            producer in operator_docs, "README.md, groovemap_operations/README.md, docs/*.md or examples/*", f"must name the producer {producer!r}"
        )

    for path in tracked_files(root, *SCANNED_EXTENSIONS):
        require(
            AGENT_INSTRUCTIONS_FILE not in path.read_text().lower(), display(path, root), "must not name a vendor-specific agent-instructions file"
        )

    require("GrooveMap" in root_readme, "README.md", "must name GrooveMap")
    require("operations-toolkit" in root_readme, "README.md", "must name operations-toolkit")

    findings += find_prohibited_material(public, root)
    findings += validate_synthetic_environment(root / "examples/toolkit.env.example", root)
    return findings


def validate_repository(root: Path = ROOT) -> None:
    """Raise ``BoundaryViolation`` listing every finding when the repository breaks a rule."""
    findings = find_repository_violations(root)
    if findings:
        raise BoundaryViolation("\n".join(findings))


def main() -> int:
    """Print each finding as ``file: rule`` and return a non-zero status when any exist."""
    try:
        validate_repository()
    except BoundaryViolation as violation:
        for finding in str(violation).splitlines():
            print(f"ERROR {finding}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
