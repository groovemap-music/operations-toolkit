#!/usr/bin/env bash
set -euo pipefail

toolkit_tmp="$(mktemp -d)"
trap 'rm -rf "${toolkit_tmp}"' EXIT

# Install the built wheel with exactly the versions uv.lock pins, so the wheel under test is the one the lock describes.
uv export --frozen --no-dev --no-emit-project --no-hashes --output-file "${toolkit_tmp}/constraints.txt" >/dev/null
uv venv "${toolkit_tmp}/venv"
uv pip install --python "${toolkit_tmp}/venv/bin/python" --constraint "${toolkit_tmp}/constraints.txt" dist/*.whl

# The wheel must install only the groovemap_operations package at its top level (no generic names such as "utilities").
python3 - dist/*.whl <<'PY'
import sys
import zipfile

tops = {name.split("/", 1)[0] for name in zipfile.ZipFile(sys.argv[1]).namelist() if not name.split("/", 1)[0].endswith(".dist-info")}
if tops != {"groovemap_operations"}:
    sys.exit(f"wheel top-level must be only groovemap_operations, found {sorted(tops)}")
PY

# The installed dependencies must be the locked ones.
locked_pika="$(sed -n 's/^pika==\([0-9.]*\).*/\1/p' "${toolkit_tmp}/constraints.txt")"
installed_pika="$("${toolkit_tmp}/venv/bin/python" -c 'import importlib.metadata as m; print(m.version("pika"))')"
test -n "${locked_pika}" && test "${locked_pika}" = "${installed_pika}"

"${toolkit_tmp}/venv/bin/python" -c 'import groovemap_operations.catalog_contract; import groovemap_operations.secrets'
# One real command from the installed wheel, needing no broker: it must exit 0.
"${toolkit_tmp}/venv/bin/groovemap-healthcheck" --help >/dev/null
for command in check-errors check-queues debug-message healthcheck monitor-queues system-monitor; do
    "${toolkit_tmp}/venv/bin/groovemap-${command}" --help | grep -q "^usage: groovemap-${command}"
    "${toolkit_tmp}/venv/bin/groovemap-${command}" --version | grep -q "^groovemap-${command} "
done
# A missing required argument is a usage error (2), distinct from "process not running" (1).
"${toolkit_tmp}/venv/bin/groovemap-healthcheck" >/dev/null 2>&1 && exit 1 || test "$?" -eq 2
"${toolkit_tmp}/venv/bin/groovemap-healthcheck" no-such-process-anywhere >/dev/null 2>&1 && exit 1 || test "$?" -eq 1
