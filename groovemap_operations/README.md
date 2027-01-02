# Operations toolkit command reference

These six commands are the supported CLI surface of the GrooveMap `operations-toolkit`.
Five are observational. `groovemap-debug-message` is the exception. Changes state: gets and requeues one message, which can change delivery order. Their output can reflect live deployment or catalog
data, so run them with least-privileged access and keep captured output out of public artifacts.

The examples run from the deployment's Compose project directory, with `toolkit` set to the path
of this checkout (`toolkit=/path/to/operations-toolkit`). `uv run --project "$toolkit"` uses the
checkout's environment while Docker Compose reads the project in the current directory; a bare
`uv run` outside the checkout fails with `Failed to spawn`. From any other directory, set
`COMPOSE_FILE` (and, if needed, `COMPOSE_PROJECT_NAME`) for the commands that read Compose.

## `groovemap-check-errors [minutes]`

Reads recent Docker Compose logs for the catalog pipeline services and groups lines matching
error, exception, traceback, and processing-failure patterns.

- `minutes` is a whole number from 1 to 525600 (one year), optional, and defaults to `60`. Any
  other value is a usage error: a one-line message on stderr and exit status 2, before any log is
  read.
- Requires the Docker CLI and access to the target Compose project.
- Reads the services named in `GROOVEMAP_SERVICES` (default `extractor-discogs`,
  `extractor-musicbrainz`, `graphinator`, `tableinator`, `brainzgraphinator`, and
  `brainztableinator`) through `docker compose logs` with a 60-second subprocess timeout. A
  `GROOVEMAP_SERVICES` value that is not a list of valid service names is reported on stderr
  before any log is read, with exit status 2 (a bad setting is a usage error, like a bad argument).
- Groups matching lines by error shape and prints a total count; it does not alter containers or
  logs.
- Error lines found in the logs are an observation and do not change the exit status.
- What counts as an error line is one definition shared with `groovemap-system-monitor`: a JSON
  line whose `level` is `error`/`critical`/`fatal`, a console line with `ERROR`, `CRITICAL`,
  `FATAL` or `PANIC` (also PostgreSQL's `ERROR:`/`FATAL:` and Neo4j's `ERROR`), RabbitMQ's
  `[error]`/`[critical]`, a traceback, an exception name, `Failed to process` or a `❌` line. The
  word "error" or "Failed" inside an informational line (`errors=0`, `0 Failed, 500 OK`,
  `MIRROR_ERRORS=0`) does not count.
- With the default service list (`GROOVEMAP_SERVICES` unset), a default service that has no
  container and is not enabled in the Compose project (for example the MusicBrainz services
  behind an optional `musicbrainz` profile on a Discogs-only install) prints `not enabled in this
  Compose project` and is not a failure. The enabled names come from `docker compose config
  --services`; only the names are read, and the rendered configuration is never printed. A
  service that is enabled but has no container, a service named in `GROOVEMAP_SERVICES`, a
  project where no default service is enabled (wrong project or directory), and a failed
  `config` call all stay failures (exit status 1).
- Each service is reported as one of four different things, never as `No errors found` unless
  its container is running and its logs were read: `no container` (the service has none, or is
  not defined), `not running (<state>)` (a stopped container; its logs are still scanned),
  `Could not read logs:` with the first line of Docker's stderr (permissions, a timeout), or
  Docker not answering (the same first line, for every service). The remaining services are
  still read, and the command then names the services it could not confirm on stderr and exits
  with status 1.
- Ctrl+C ends the command with `Interrupted.` on stderr and exit status 130, with no traceback. If the `docker` binary is not installed, the
  command prints `Error: Docker CLI not found on PATH` to stderr and exits with status 1.

```bash
uv run --project "$toolkit" groovemap-check-errors 30
```

## `groovemap-check-queues`

Takes two samples of the RabbitMQ Prometheus `/metrics/detailed` endpoint (default
`http://localhost:15692`) `RABBITMQ_SAMPLE_INTERVAL` seconds apart (default 5). It prints total,
ready and unacknowledged counts, consumers, consumer tags with connection names, and
publish/acknowledgement rates for queues named with the catalog contract prefixes
(`DISCOGS_EXCHANGE_PREFIX`, `MUSICBRAINZ_EXCHANGE_PREFIX`). It prints `No consumer queues found!`
when none match.

- Reads no management API statistics, so it works with management metrics collection disabled.
  Needs no credentials; see [configuration](../docs/configuration.md) for `RABBITMQ_PROMETHEUS_URL`,
  `RABBITMQ_CONTAINER`, and `RABBITMQ_SAMPLE_INTERVAL`. The connection-name lookup needs the
  Docker CLI.
- Quorum-queue counters that `rabbitmqctl list_queues` prints are refreshed every few seconds, so right after a publish or a peek
  they can lag by some seconds. A passive queue declare reads the live count. This command reads the Prometheus endpoint, not `list_queues`.
- A `RABBITMQ_SAMPLE_INTERVAL` that is not a number of seconds from 1 to 3600, or a
  `RABBITMQ_CONTAINER` that is not a valid Docker name (for example one starting with a dash), is reported on
  stderr in one line, with exit status 2, before the broker is contacted.
- Connection names come from `docker exec <container> rabbitmqctl` (`list_consumers` joined with
  `list_channels` and `list_connections pid name client_properties`; a connection shows the `connection_name` its client set, the address pair only when it set none), checked against a real RabbitMQ container by `just test-integration` (it prints the broker version it ran against) with
  `management_agent.disable_metrics_collector = true`. If that lookup fails, the rest of the
  report is still printed and the consumer details say they are unavailable, with the first line of the error `rabbitmqctl` gave.
- A rate is `n/a` when a counter decreased between samples (broker restart or queue recreated).
- Does not declare, bind, purge, acknowledge, or delete queues.
- An HTTP 200 whose body is not Prometheus metrics (a proxy sign-in page, an empty body, JSON, the
  wrong port) is a failed read: one line on stderr and exit status 1, not an empty broker.
- Ctrl+C ends the command with `Interrupted.` on stderr and exit status 130, with no traceback.
- Reports connection, HTTP and other request failures (for example a `RABBITMQ_PROMETHEUS_URL`
  with a wrong or missing scheme, or a bad port) on stderr with the endpoint scheme, host and
  port only, never the URL's credentials, and exits with status 1. An unparseable URL is shown
  as `<unparseable URL>`. `No consumer queues found!` is a successful read of a broker with no queues and exits 0, as does
  a report whose consumer details are unavailable.

```bash
uv run --project "$toolkit" groovemap-check-queues
```

## `groovemap-monitor-queues [seconds]`

Repeatedly reads the RabbitMQ Prometheus `/metrics/detailed` endpoint, clears the terminal, and
displays ready, unacknowledged, and total counts plus publish and acknowledgement rates computed
from consecutive refreshes (`-` on the first refresh or after a counter reset). Queues with
unacknowledged messages are highlighted.

- `seconds` is a whole number from 1 to 86400 (one day) passed to the refresh sleep, optional,
  and defaults to `5`. Zero, a negative number, a non-integer or a larger value is a usage error:
  a one-line message on stderr and exit status 2, before the broker is contacted.
- Stop with Ctrl+C.
- An empty successful response is displayed distinctly from a connection failure.
- Displays queues named with the catalog contract prefixes; it does not declare, bind,
  purge, acknowledge, or delete them.

```bash
uv run --project "$toolkit" groovemap-monitor-queues 10
```

## `groovemap-debug-message <entity> [consumer]`

Changes state: gets and requeues one message, which can change delivery order. Avoid it on production queues.

Peeks at one supported catalog-event queue using `basic_get`, immediately requeues the
delivery with `basic_nack`, and then reports required/optional field shape.

- Discogs entities: `artists`, `labels`, `masters`, `releases`.
- MusicBrainz entities: `artists`, `labels`, `release-groups`, `releases`.
- Discogs consumers are `graphinator` and `tableinator`; MusicBrainz consumers are
  `brainzgraphinator` and `brainztableinator`. The default is `graphinator`, so omitting the
  consumer selects the Discogs entity vocabulary.
- The selected queue is `groovemap-discogs-{consumer}-{entity}` for Discogs or
  `groovemap-musicbrainz-{consumer}-{entity}` for MusicBrainz under default prefixes.
- An invalid or missing entity, or an unknown consumer, is a usage error: argparse prints a one-line
  message and exits `2` before the broker is contacted.
- An empty queue prints `No message available in queue` and exits `0`.
- Connects to `RABBITMQ_HOST`:`RABBITMQ_PORT` in `RABBITMQ_VHOST` (default `localhost:5672`,
  vhost `/`) and prints that endpoint as `Broker:` before peeking. An invalid setting (for example
  `RABBITMQ_PORT`) is reported on stderr without connecting, with exit status 2.
- **TLS.** On loopback (`localhost`, `127.0.0.0/8`, `::1`) the peek uses plain AMQP. For any other
  host it uses TLS by default, on port 5671 unless `RABBITMQ_PORT` is set, and always checks the
  certificate chain and the host name: the system trust store, or the CA in `RABBITMQ_TLS_CA_FILE`
  for a private CA. There is no option to skip verification. `RABBITMQ_TLS=false` to a host that is
  not loopback is refused (exit status 2, naming the host and no credential) unless
  `RABBITMQ_ALLOW_PLAINTEXT=true` states that the network is private and trusted. A failed
  handshake (wrong CA, wrong host name, expired certificate) is an error that exits 1.
- The password is read in process and sent to the broker only; it is never on a command line, so it
  is not visible in `ps`.
- A broker that cannot be reached, a refused login, a missing queue (`404 NOT_FOUND`), and a
  body that is not a JSON object print `Error: could not peek at <queue>:` on stderr, followed
  by the error type and its cause, and exit `1`. Any delivery obtained before the failure has
  already been requeued. The RabbitMQ password is never printed.
- The command prints message fields and up to 1,000 characters of the message. Treat output as
  operational data.
- A peek is not read-only. A requeued delivery is a redelivery: the next consumer sees the head
  message with `redelivered=True`, so a consumer that treats `redelivered` as "a previous attempt
  failed" will misread it. On a quorum queue, RabbitMQ 4.4.0 also showed the head message with
  an `x-acquired-count` header that had grown (25 after repeated peeks), so peeks are counted
  there too. The delivery order can change as well.
- Quorum queues, RabbitMQ 4.3 and later (per RabbitMQ's
  [quorum queues](https://www.rabbitmq.com/docs/quorum-queues),
  [negative acknowledgements](https://www.rabbitmq.com/docs/nack) and
  [consumer acknowledgements](https://www.rabbitmq.com/docs/confirms) pages): `basic.nack` with
  requeue increments only `x-acquired-count`, never `x-delivery-count`, and the `delivery-limit`
  (default 20) is based on the delivery count. Repeated completed peeks therefore cannot by
  themselves push a message to its delivery limit or dead-letter it, which matches the observed
  `x-acquired-count` of 25 with the message still queued. On RabbitMQ 4.0 to 4.2 the counting
  rules differed; these facts are not claimed there.
- Exception: if a peek dies or its channel or connection closes before the `basic_nack` (a crash,
  Ctrl-C, a network drop), the broker redelivers the message as a failed delivery. That
  increments `x-delivery-count` and does count toward the `delivery-limit`.
- Every peek still sets `redelivered=True` for the next consumer. Do not peek a production queue
  whose consumers act on `redelivered` or `x-acquired-count`, or when an interrupted peek is
  unacceptable. The code cannot avoid this: `basic_get` followed by `basic_nack(requeue=True)` is
  the only way this command reads a body without consuming it, and AMQP 0-9-1 has no
  non-destructive read. A mark-free browse would need a different mechanism (for example a
  stream queue) and is out of scope here.

```bash
uv run --project "$toolkit" groovemap-debug-message releases graphinator
```

### Media block on `releases` messages

Both producers attach the additive canonical `media` object to `releases` events under
[ADR 0007](https://github.com/groovemap-music/design/blob/main/docs/adr/0007-canonical-media-taxonomy.md).
The command lists `media` as an optional field for both sources; MusicBrainz `releases` can also
carry `media_raw`, the producer's raw
`{format, format_id, position, title, track_count}` medium list. The lightweight triage check
requires `media` to be an object with list-valued `families` and `items`, a string
`taxonomy_version`, and an `unmapped` object with list-valued `formats` and `descriptions`.
`media_raw` is checked only as a list of objects, not as a full schema validation. A malformed
present value produces a specific issue such as `media.families: expected list`; an absent
optional value is printed as `not present`, not treated as an error.

Example release payloads carrying `media` (Discogs) and `media`/`media_raw` (MusicBrainz) are in
[`examples/discogs-release-with-media.json`](../examples/discogs-release-with-media.json) and
[`examples/musicbrainz-release-with-media.json`](../examples/musicbrainz-release-with-media.json).

## `groovemap-healthcheck [--substring] <process-name>`

Scans the local process table for a process whose executable name (basename of `argv[0]`, or the
process name), script (basename of `argv[1]`, which covers console-script paths) or `-m` module
equals the requested name exactly. Operands of other programs, such as `tail -f graphinator.log`
or `vim graphinator.py`, do not match. The healthcheck process and all of its ancestors are
excluded so it cannot match itself.

- Exits `0` and prints one line with the matching pid and what matched, or exits `1` and prints one
  line saying what was searched for.
- `--substring` restores the loose behaviour: the name anywhere in any command-line argument.
- Reads process metadata only; it does not signal or restart processes.
- Through `just healthcheck <name> [--substring]` a miss prints only that line (the recipe uses
  `[no-exit-message]`, so just adds no "recipe failed" line).

```bash
uv run --project "$toolkit" groovemap-healthcheck catalog-api
```

## `groovemap-system-monitor`

Runs a combined snapshot of Docker Compose containers, RabbitMQ catalog queues, Neo4j node
counts, PostgreSQL table statistics, and recent service error lines.

- Requires the Docker CLI, and the deployment-provided database command-line clients
  (`cypher-shell` and `psql`) inside their containers.
- Reads the active Compose project, the RabbitMQ Prometheus endpoint (`RABBITMQ_PROMETHEUS_URL`),
  database containers `NEO4J_CONTAINER` and `POSTGRES_CONTAINER` (default `groovemap-neo4j` and
  `groovemap-postgres`), and the last 50 log lines of the same `GROOVEMAP_SERVICES` as
  `groovemap-check-errors`. An invalid container name or service list is a usage error: a one-line
  message on stderr and exit status 2, before anything is read.
- Database queries are read-only statistics queries: the ten most common Neo4j node labels and
  the ten largest PostgreSQL tables by row estimate.
- The error section shows at most the last five lines per service that contain `ERROR` or
  `Failed`.
- Timeouts, command errors, and unreachable endpoints are reported for that subsystem, with the
  first line of the failing command's stderr (for example `No such container: groovemap-neo4j`
  or psql's `role ... does not exist`), without stopping the remaining checks. Without the
  Docker CLI, the Docker-backed sections print `Docker unavailable: Docker CLI not found on PATH`
  while the RabbitMQ section still runs.
- The log section uses the same error-line definition as `groovemap-check-errors`, and reports a
  service with no container or a stopped container by name (`no container`, `not running
  (exited)`), counting it as not observed (exit status 1) instead of as clean. Containers are
  read with `docker compose ps -a`, so stopped ones appear in the container section too.
- An empty result is reported as such (`No containers in the Compose project`,
  `No queues declared yet`) and is not a failure; an HTTP 200 that is not Prometheus metrics is
  reported as not observed. Ctrl+C ends the command with exit status 130. When any section could not be observed, the
  command names those sections on stderr after the report and exits with status 1.
- Output can reveal topology, object counts, and log excerpts and must be handled accordingly.

```bash
uv run --project "$toolkit" groovemap-system-monitor
```

## Convenience recipes

The same commands are exposed through `just check-errors [minutes]`, `just check-queues`,
`just monitor-queues [seconds]`, `just debug-message <entity> [consumer]`,
`just healthcheck <process-name>`, and `just system-monitor`. They run in the directory `just`
is invoked from, so call them from the Compose project directory with
`just --justfile "$toolkit/Justfile" <recipe> [arguments]`.
The recipes retain the command boundaries above: five are observational, while
`just debug-message` performs the documented get-and-requeue operation: it can affect delivery
ordering and leaves `redelivered=True` and a raised `x-acquired-count` on the head message.

See the [public Python API](../docs/python-api.md), [configuration reference](../docs/configuration.md),
and [security boundary](../docs/security.md) for the reusable and operational contracts.
