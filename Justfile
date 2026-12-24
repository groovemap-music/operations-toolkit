set shell := ["bash", "-euo", "pipefail", "-c"]

default:
    @just --list

setup:
    just hygiene --fetch
    uv sync --dev --frozen

check: format-check lint typecheck coverage contract-check public-boundary-check automation-check build install-check license-check secret-scan bump-preview (hygiene "--base" "origin/main")

# Stateful locally: rewrites formatting in tracked source files; never contacts a deployment.
format:
    uv run ruff format .
    uv run ruff check --fix .

format-check:
    uv run ruff format --check .

lint:
    uv run ruff check .

typecheck:
    uv run mypy

test:
    uv run pytest --cov=utilities --cov-report=term-missing --cov-report=xml

coverage: test

contract-check:
    uv run python scripts/check-contracts.py

public-boundary-check:
    uv run python scripts/check_public_boundary.py

automation-check:
    uv run python scripts/check_automation.py

build:
    uv build --out-dir dist --clear

install-check: build
    bash scripts/install-check.sh

license-check:
    uv run python scripts/check-license.py
    uv run pip-licenses --fail-on "GPL-2.0-only;GPL-3.0-only;AGPL-3.0-only"

secret-scan:
    gitleaks git --redact --no-banner
    gitleaks dir . --redact --no-banner

# CI's required publication-hygiene step, at the revision this repository pins reusable-ci.yml to.
hygiene *args:
    #!/usr/bin/env bash
    set -euo pipefail
    set -- {{args}}
    verifier=scripts/verify_automation_pin.py
    # Offline and fail-closed: every automation reference must be '@<40 lowercase hex> # vX.Y.Z'.
    pin="$(python3 -I "$verifier" --offline --print reusable-ci.yml)"
    cache="$(git rev-parse --git-common-dir)/publication-hygiene"
    script="$cache/$pin.py"
    # The marker records that $pin was verified as the commit its tag peels to before the script was fetched.
    verified="$script.verified"
    if [[ "${1:-}" == --fetch ]]; then
      if [[ ! -s "$script" || ! -f "$verified" ]]; then
        # Never fetch or run automation code for a pin that is not the release it names.
        [[ "$(python3 -I "$verifier" --print reusable-ci.yml)" == "$pin" ]]
        mkdir -p "$cache"
        work="$(mktemp -d "$cache/fetch.XXXXXX")"
        trap 'rm -rf "$work"' EXIT
        git init --quiet --bare "$work/source"
        git --git-dir="$work/source" fetch --quiet --depth=1 --no-tags https://github.com/groovemap-music/automation.git "$pin"
        git --git-dir="$work/source" show "$pin:scripts/publication-hygiene.py" > "$work/script.py"
        mv "$work/script.py" "$script"
        : > "$verified"
      fi
      exit 0
    fi
    if [[ ! -s "$script" || ! -f "$verified" ]]; then
      echo "ERROR publication hygiene for $pin is not fetched and verified; run: just hygiene --fetch" >&2
      exit 2
    fi
    exec python3 -I -B "$script" "$@"

audit:
    uv run pip-audit

bump-preview:
    uv run cz bump --dry-run --changelog --yes --check-consistency

# Update local version metadata and changelog only; do not commit, tag, push, or publish.
# The wrapper keeps a hand-written `## Unreleased` section as `### Release notes` under the new version.
bump:
    uv run python scripts/bump_keeping_release_notes.py
    uv lock

release-dry-run: check
    bash scripts/release-dry-run.sh

# Create private backup and sanitized mirror evidence only; never change a remote.
history-rehearsal source-repository output-directory:
    PLANNING_ARCHIVE_REPO="${PLANNING_ARCHIVE_REPO}" bash scripts/rehearse-history-sanitization.sh "{{source-repository}}" "{{output-directory}}"

# Observational: reads recent Compose logs and writes only its terminal report.
check-errors *args:
    uv run groovemap-check-errors {{args}}

# Observational: reads one rabbitmq_prometheus /metrics/detailed snapshot without changing queues.
check-queues:
    uv run groovemap-check-queues

# Stateful broker peek: immediately requeues one delivery and may change delivery order.
debug-message *args:
    uv run groovemap-debug-message {{args}}

# Observational: reads the local process table and signals no processes.
healthcheck process:
    uv run groovemap-healthcheck {{process}}

# Observational: repeatedly reads queue statistics until interrupted.
monitor-queues *args:
    uv run groovemap-monitor-queues {{args}}

# Observational: reads deployment health and statistics without applying changes.
system-monitor:
    uv run groovemap-system-monitor
