set shell := ["bash", "-euo", "pipefail", "-c"]

default:
    @just --list

# A failed hygiene fetch warns on a workstation (the install stands) and fails under CI.
# Install the frozen environment, then fetch the publication-hygiene script.
setup:
    #!/usr/bin/env bash
    set -euo pipefail
    uv sync --dev --frozen
    if ! just hygiene --fetch; then
      under_ci=true
      case "${CI:-}" in "" | false | 0) under_ci=false ;; esac
      if [[ "$under_ci" == true ]]; then
        echo "ERROR publication hygiene could not be fetched; CI requires it." >&2
        exit 1
      fi
      {
        echo "WARNING the environment is installed, but the publication-hygiene script was NOT fetched (see the error above)."
        echo "  What is missing: the script 'just check' runs as its last step. Locally 'just check' skips it with a warning; CI fails without it."
        echo "  To get it, once the repository https://github.com/groovemap-music/automation.git is reachable: just hygiene --fetch"
      } >&2
    fi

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

# CI runs this on every push (integration-command); `check` leaves it out.
# Needs Docker and the RabbitMQ image: starts a throwaway broker container and removes it.
test-integration:
    uv run pytest -m integration --no-cov tests/integration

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

# `--optional` (what `check` passes) skips with a warning when the script is not fetched, except under CI.
# Run CI's publication-hygiene step at the revision this repository pins reusable-ci.yml to.
hygiene *args:
    #!/usr/bin/env bash
    set -euo pipefail
    set -- {{args}}
    optional=false
    if [[ "${1:-}" == --optional ]]; then
      optional=true
      shift
    fi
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
      under_ci=true
      case "${CI:-}" in "" | false | 0) under_ci=false ;; esac
      if [[ "$optional" == true && "$under_ci" == false ]]; then
        echo "WARNING publication hygiene for $pin is not fetched and verified, so this local check skipped it; CI requires it. Run: just hygiene --fetch" >&2
        exit 0
      fi
      echo "ERROR publication hygiene for $pin is not fetched and verified; run: just hygiene --fetch" >&2
      exit 2
    fi
    exec python3 -I -B "$script" "$@"

audit:
    uv run pip-audit

# Statuses 16 (release prepared, untagged), 3 (no commit since the tag) and 21 (commits that cannot bump) are accepted.
# Observational: previews the next version and changelog; any other Commitizen status fails.
bump-preview:
    uv run python scripts/check_bump_preview.py

# Update local version files and changelog only (keeps `## Unreleased` notes); never commits, tags, pushes or publishes.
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

# Observational: two rabbitmq_prometheus samples for rates, plus rabbitmqctl in the broker container for consumers.
[no-cd]
check-queues:
    uv run --project {{quote(justfile_directory())}} groovemap-check-queues

# Details: groovemap_operations/README.md (redelivered=True, x-acquired-count, delivery-limit when interrupted).
# Changes state: gets and requeues one message, which can change delivery order. Avoid on production queues.
[no-cd]
debug-message *args:
    uv run --project {{quote(justfile_directory())}} groovemap-debug-message {{args}}

# [no-exit-message] drops just's extra "recipe failed" line; a miss exits 1 with the tool's own message.
# Observational: reads the local process table and signals no processes.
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
