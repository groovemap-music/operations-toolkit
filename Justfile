set shell := ["bash", "-euo", "pipefail", "-c"]

default:
    @just --list

setup:
    just hygiene --fetch
    uv sync --dev --frozen

check: format-check lint typecheck coverage contract-check public-boundary-check automation-check build install-check license-check secret-scan bump-preview (hygiene "--optional" "--base" "origin/main")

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
    uv run pytest --cov=groovemap_operations --cov-report=term-missing --cov-report=xml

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
# `--optional` (what `check` passes) skips with a warning when the script is not fetched, except under CI.
hygiene *args:
    #!/usr/bin/env bash
    set -euo pipefail
    set -- {{args}}
    optional=false
    if [[ "${1:-}" == --optional ]]; then
      optional=true
      shift
    fi
    pin="$(cat .github/workflows/*.yml | sed -nE 's#^[[:space:]]*(-[[:space:]]+)?uses:[[:space:]]*groovemap-music/automation/\.github/workflows/reusable-ci\.yml@([^[:space:]]+).*#\2#p' | sort -u)"
    if [[ ! "$pin" =~ ^[0-9a-f]{40}$ ]]; then
      echo "ERROR .github/workflows/*.yml must pin reusable-ci.yml to exactly one full commit SHA" >&2
      exit 2
    fi
    cache="$(git rev-parse --git-common-dir)/publication-hygiene"
    script="$cache/$pin.py"
    if [[ "${1:-}" == --fetch ]]; then
      if [[ ! -s "$script" ]]; then
        mkdir -p "$cache"
        work="$(mktemp -d "$cache/fetch.XXXXXX")"
        trap 'rm -rf "$work"' EXIT
        git init --quiet --bare "$work/source"
        git --git-dir="$work/source" fetch --quiet --depth=1 --no-tags https://github.com/groovemap-music/automation.git "$pin"
        git --git-dir="$work/source" show "$pin:scripts/publication-hygiene.py" > "$work/script.py"
        mv "$work/script.py" "$script"
      fi
      exit 0
    fi
    if [[ ! -s "$script" ]]; then
      under_ci=true
      case "${CI:-}" in "" | false | 0) under_ci=false ;; esac
      if [[ "$optional" == true && "$under_ci" == false ]]; then
        echo "WARNING publication hygiene for $pin is not fetched, so this local check skipped it; CI requires it. Run: just hygiene --fetch" >&2
        exit 0
      fi
      echo "ERROR publication hygiene for $pin is not fetched; run: just hygiene --fetch" >&2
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

release-dry-run: check (hygiene "--history")
    bash scripts/release-dry-run.sh

# Create private backup and sanitized mirror evidence only; never change a remote.
history-rehearsal source-repository output-directory:
    PLANNING_ARCHIVE_REPO="${PLANNING_ARCHIVE_REPO}" bash scripts/rehearse-history-sanitization.sh "{{source-repository}}" "{{output-directory}}"

# Operator wrappers run in the directory `just` is invoked from (`[no-cd]`), not this checkout, so
# Docker Compose finds the deployment's project there; `uv run --project` still uses this checkout's
# environment. From the Compose project directory: just --justfile <checkout>/Justfile check-errors 30

# Observational: reads recent Compose logs and writes only its terminal report.
[no-cd]
check-errors *args:
    uv run --project {{quote(justfile_directory())}} groovemap-check-errors {{args}}

# Observational: reads one rabbitmq_prometheus /metrics/detailed snapshot without changing queues.
[no-cd]
check-queues:
    uv run --project {{quote(justfile_directory())}} groovemap-check-queues

# Stateful broker peek: requeues one delivery, which may change delivery order, sets redelivered=True and
# raises x-acquired-count on quorum queues. On RabbitMQ 4.3+ a completed peek does not count toward
# delivery-limit, but one interrupted before its nack does. Avoid on production queues.
[no-cd]
debug-message *args:
    uv run --project {{quote(justfile_directory())}} groovemap-debug-message {{args}}

# Observational: reads the local process table and signals no processes.
# A miss exits 1 with the tool's own one-line message; [no-exit-message] drops just's extra
# "recipe failed" line.
[no-cd]
[no-exit-message]
healthcheck process *flags:
    @uv run --project {{quote(justfile_directory())}} groovemap-healthcheck {{flags}} {{process}}

# Observational: repeatedly reads queue statistics until interrupted.
[no-cd]
monitor-queues *args:
    uv run --project {{quote(justfile_directory())}} groovemap-monitor-queues {{args}}

# Observational: reads deployment health and statistics without applying changes.
[no-cd]
system-monitor:
    uv run --project {{quote(justfile_directory())}} groovemap-system-monitor
