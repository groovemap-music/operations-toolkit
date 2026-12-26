# Changelog

All notable changes to the GrooveMap operations toolkit will be documented here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this
project uses Semantic Versioning.

## v0.1.1 (2026-12-25)

### Release notes

v0.1.0 has its annotated tag but no release artifacts: its Release workflow run ended in
`startup_failure` before any job started, because the workflow did not grant `packages: write`, which
the shared reusable release workflow requires even when no image is published. Use v0.1.1 for the
release artifacts and attestations.

### Fix

- **release**: grant packages write to the release workflow

## v0.1.0 (2026-12-25)

### Release notes

- Extract the operator CLI release unit from the GrooveMap monorepo.
- Read deployment names from the environment instead of assuming the reference deployment on
  the Docker host: `RABBITMQ_HOST`, `RABBITMQ_PORT` and `RABBITMQ_VHOST` for
  `groovemap-debug-message`; `NEO4J_CONTAINER` and `POSTGRES_CONTAINER` for
  `groovemap-system-monitor`; and `GROOVEMAP_SERVICES` for the log scans of
  `groovemap-check-errors` and `groovemap-system-monitor`. The other settings the tools read
  (exchange prefixes, the Prometheus URL, the broker container, the RabbitMQ account and password
  files, and the Neo4j and PostgreSQL accounts) are documented in
  [configuration](docs/configuration.md).
- The RabbitMQ behaviour in the [command reference](groovemap_operations/README.md) was tested on
  RabbitMQ 4.4.0 before this release (the consumer connection-name lookup and the peek observations);
  the quorum-queue counting rules there come from RabbitMQ's documentation. None of it was rechecked
  against a broker for v0.1.0.

### Feat

- **utilities**: read queue counts and rates from rabbitmq_prometheus
- **contracts**: promote per-producer catalog-events contracts
- **debug-message**: validate the media block in release payloads

### Fix

- **release**: accept only the named bump-preview states
- **output**: label PostgreSQL columns, drop emoji and clear codes when piped, correct copy
- **check-queues**: show the consumer's own connection name and say which container failed
- **cli**: bound every interval and window, and reject a bad RABBITMQ_SAMPLE_INTERVAL
- **packaging**: ship a uniquely named package and test the wheel the lock describes
- **healthcheck**: report the argument position, not its value, on a substring match
- **healthcheck**: match the executable, script or -m module exactly by default
- **release**: start the first changelog at the extraction commit
- **check**: run offline in a fresh clone and judge only tracked files
- **release**: scan full history in the release gate and record the reviewed exception
- **utilities**: read broker, container and service names from the environment
- **utilities**: report an unreadable secret file instead of crashing
- **utilities**: mask credentials in log excerpts before printing
- **utilities**: match error levels case-sensitively and group by message in check-errors
- **utilities**: give every command an argparse parser with --help and --version
- **utilities**: report observation failures with their cause and exit 1
- **run**: make the documented operator commands work from the Compose project directory
- **check-queues**: never print the metrics URL's credentials on request errors
- **release**: re-vendor bump wrapper from automation 63ea120
- **release**: keep hand-written release notes across just bump
- **deps**: preserve safe queue peeks with Pika 1.5
- **queue**: reject deliveries without acknowledgement tags
- **utilities**: read Neo4j in read mode and keep odd label names in monitor
- **utilities**: satisfy mypy in system monitor
- **utilities**: report a missing Docker CLI instead of crashing
- **deps**: upgrade msgpack past CVE-2026-114613
- **utilities**: sum published counter across exchange series
- **deps**: upgrade filelock to 4.2.1 past CVE-2026-112940
- **deps**: update certifi to 2026.10.19
- **deps**: update urllib3 to 2.8.0 (#14)
- **license**: adopt approved MIT terms

### Refactor

- **utilities**: isolate observational transports
- **catalog-contract**: adapt the binding to the split producers

### Perf

- **utilities**: read Neo4j node counts from the count store
