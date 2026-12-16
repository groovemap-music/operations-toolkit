#!/usr/bin/env bash
set -euo pipefail

toolkit_tmp="$(mktemp -d)"
trap 'rm -rf "${toolkit_tmp}"' EXIT

uv venv "${toolkit_tmp}/venv"
uv pip install --python "${toolkit_tmp}/venv/bin/python" dist/*.whl
"${toolkit_tmp}/venv/bin/python" -c 'import utilities.catalog_contract; import utilities.secrets'
for command in check-errors check-queues debug-message healthcheck monitor-queues system-monitor; do
    "${toolkit_tmp}/venv/bin/groovemap-${command}" --help | grep -q "^usage: groovemap-${command}"
    "${toolkit_tmp}/venv/bin/groovemap-${command}" --version | grep -q "^groovemap-${command} "
done
# A missing required argument is a usage error (2), distinct from "process not running" (1).
"${toolkit_tmp}/venv/bin/groovemap-healthcheck" >/dev/null 2>&1 && exit 1 || test "$?" -eq 2
"${toolkit_tmp}/venv/bin/groovemap-healthcheck" no-such-process-anywhere >/dev/null 2>&1 && exit 1 || test "$?" -eq 1
