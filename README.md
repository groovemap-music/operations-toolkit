# GrooveMap operations toolkit

`operations-toolkit` is a set of command-line utilities for operators who inspect a running
GrooveMap deployment. The tools are primarily observational and credential-conscious. They
report:

- queue activity (RabbitMQ);
- recent service errors;
- process presence;
- container health;
- database statistics (Neo4j and PostgreSQL).

`groovemap-debug-message` is the narrow stateful exception. Changes state: gets and requeues one message, which can change delivery order. The tools do not purge queues, modify
databases, restart services, or publish deployment configuration.

## Quick start

You need a checkout of this repository, [mise](https://mise.jdx.dev/), and Docker (only for the
commands that read containers, plus the connection-name lookup in `groovemap-check-queues`). `mise install` provides the pinned Python 3.14, `uv`, `just`,
and `gitleaks`.

```bash
mise install
just setup
just healthcheck python       # exit code 0 if a process with that executable name is running, 1 if not
```

To use the commands without a checkout, install the wheel that `just build` writes to `dist/`, for example
`uv tool install dist/groovemap_operations_toolkit-<version>-py3-none-any.whl` (Python 3.14 is required);
the six `groovemap-*` commands are then on your `PATH`.

Commands that inspect a deployment run from that deployment's Compose project directory, with
the [configuration](docs/configuration.md) set in your environment. A bare `uv run` only finds
the commands inside this checkout, so point it at the checkout with `--project` instead of
changing into it:

```bash
toolkit=/path/to/operations-toolkit   # this checkout, after `just setup`
cd /path/to/deployment                # the directory holding the deployment's Compose file
uv run --project "$toolkit" groovemap-check-queues       # RabbitMQ queue snapshot
uv run --project "$toolkit" groovemap-check-errors 30    # service errors from the last 30 minutes
just --justfile "$toolkit/Justfile" check-errors 30      # the same command through its just wrapper
```

The operator `just` wrappers run in the directory you invoke them from, not in the checkout, so
Docker Compose finds the deployment's project there. Running a Docker-backed command anywhere
else, including the checkout itself, needs `COMPOSE_FILE` set to the deployment's Compose file
(and `COMPOSE_PROJECT_NAME` when the project name is not that file's directory name); otherwise
Docker Compose reports `no configuration file provided`.

## Supported commands

| Command | Purpose |
| --- | --- |
| `groovemap-check-errors` | Summarize recent error-shaped service log lines. |
| `groovemap-check-queues` | Print a point-in-time RabbitMQ queue snapshot. |
| `groovemap-monitor-queues` | Refresh RabbitMQ queue counts until interrupted. |
| `groovemap-debug-message` | Changes state: gets and requeues one message, which can change delivery order. Peeks at one catalog message, requeues it, and validates its shape. Avoid on production queues. |
| `groovemap-healthcheck` | Report whether a matching process is present. |
| `groovemap-system-monitor` | Combine container, queue, graph, relational, and log observations. |

The [command reference](groovemap_operations/README.md) documents arguments, data access, output, and
failure behavior for every command. The [public Python API](docs/python-api.md) defines the
smaller reusable library surface; other module functions are command implementation details.

## Development

Install the pinned tools and run the credential-free repository gate:

```bash
mise install
just setup
just check
```

Tests use synthetic responses and do not contact a live deployment. The validation and local
maintenance recipes are:

| Recipe | Contract |
| --- | --- |
| `just setup` | Install the frozen development environment, then fetch the publication-hygiene script. If the fetch fails the install stands and `setup` prints what is missing and how to get it (`just hygiene --fetch`); under CI it fails. |
| `just format-check` / `just lint` / `just typecheck` | Check formatting, lint, and Python types independently. |
| `just test-integration` | Start a throwaway RabbitMQ container, attach a named consumer, and run `check-queues` and one peek against it. Needs Docker; CI runs it on every push, `just check` does not. |
| `just test` / `just coverage` | Run the same unit suite with coverage; `coverage` is the alias used by `check` and CI. |
| `just contract-check` | Verify both promoted producer contracts and generated bindings against their provenance digests. |
| `just public-boundary-check` / `just automation-check` | Check public artifacts and immutable GitHub automation. The boundary check reads only files git tracks, and each failure names the file and the rule. |
| `just build` / `just install-check` | Build distributions and verify the wheel in an isolated environment. |
| `just license-check` / `just secret-scan` / `just bump-preview` | Check licenses, Git history and worktree secrets, and version consistency. |
| `just hygiene --base origin/main` | Repository extension: run the publication-hygiene script CI runs at the automation revision `reusable-ci.yml` pins. `just setup` fetches it (`just hygiene --fetch`; a failed fetch is a warning locally, an error under CI) only after `scripts/verify_automation_pin.py` confirms the pinned SHA is the commit its `# vX.Y.Z` tag peels to in `groovemap-music/automation`; `check` runs it offline, and when it is not fetched and verified `check` warns and skips it locally but fails under CI (`CI=true`). `just release-dry-run` always requires it. |
| `just check` | Run every credential-free validation capability above. |
| `just audit` | Run the separate, network-backed vulnerability audit. |
| `just format` | Rewrite tracked Python formatting and apply safe Ruff fixes locally. |
| `just bump` | Update local version files, changelog, and lock data without committing, tagging, or publishing. The changelog starts at the extraction commit; see [Release compliance](docs/release-compliance.md#first-release-and-the-changelog-start). |
| `just release-dry-run` | Run `check`, a full-history `just hygiene --history` scan, then build checksums, an SBOM, notices, and exact-source provenance without publishing. |
| `just history-rehearsal SOURCE OUTPUT` | Create private backup and sanitized-history evidence; never change a remote. |

The repository-owned [coverage policy](docs/coverage-policy.md) records the measured utility
baseline and the ratchet enforced by local checks, the required CI job, and Codecov. Pull
requests from maintainers and Dependabot use the same actor-independent `required` job and
therefore the same coverage floor.

Running bare `just` lists those recipes plus the six operator wrappers documented in the
[command reference](groovemap_operations/README.md): `just check-errors`, `just check-queues`,
`just monitor-queues`, `just healthcheck`, and `just system-monitor` are observational;
`just debug-message` is the stateful one. Changes state: gets and requeues one message, which can change delivery order. Unlike the other
recipes, these six run in the directory `just` is invoked from; see [Quick start](#quick-start).

## Safe configuration

Copy [examples/toolkit.env.example](examples/toolkit.env.example) and replace its reserved
example values only in an untracked operator environment. Secret-file variables take
precedence over direct secret variables; never place secret values in shell history,
documentation, fixtures, or commits.

Live commands should run from the deployment's Compose project directory (as in
[Quick start](#quick-start)) with least-privileged monitoring accounts. Some output can contain deployment metadata or catalog
message content, so handle command output as operational data and do not attach it to public
issues.

## Repository boundary

This repository owns the six CLIs, the local catalog-event naming adapter, and the
secret-file lookup helper. Deployment topology and operator procedures belong in private
infrastructure repositories. Producer event schemas belong to
[`discogs-ingestion`](https://github.com/groovemap-music/discogs-ingestion) and
[`musicbrainz-ingestion`](https://github.com/groovemap-music/musicbrainz-ingestion); this
repository consumes their separately promoted contracts through the recorded
[Discogs](contracts/catalog-events/v1/discogs/source.json) and
[MusicBrainz](contracts/catalog-events/v1/musicbrainz/source.json) provenance.

See the [documentation index](docs/README.md) for architecture, configuration, security, and
source-history guidance.

## License

The current tree is licensed under the [MIT License](LICENSE). Historical revisions retain
the license terms that applied to them.
