# Integration tests

`just test-integration` starts throwaway containers with fake credentials and runs the toolkit
against them. CI runs it on every push; `just check` does not. It needs Docker and pulls an image
only when it is absent.

## Images

Every image the suite starts is named in [`tests/integration/compose.yml`](../tests/integration/compose.yml).
Dependabot watches that file (`docker-compose` entry in `.github/dependabot.yml`) and the tests read the
image from it, so a bump there is the whole change. `tests/test_integration_images.py` fails if the test
module and the file disagree or Dependabot stops watching the directory. Set
`GROOVEMAP_RABBITMQ_TEST_IMAGE` or `GROOVEMAP_NEO4J_TEST_IMAGE` to try another image.

## Versions checked

| Service | Version | Where it was run |
|---|---|---|
| RabbitMQ | 4.4.0 | Run against the image pinned in `compose.yml` in CI; the run prints the broker version it saw. |
| Neo4j | the image in `compose.yml` | The Neo4j test ran only in CI. It has not been run on a workstation, and the run prints the version it saw. |
| PostgreSQL | none | The PostgreSQL section is covered by unit tests with a fake `docker` only. |

The node-count query uses `CALL () { ... }` subqueries, which Neo4j documents as needing 5.23 or later.
No claim of support for an older Neo4j, or for any PostgreSQL or other RabbitMQ version, is made.

## Settings copied from the deployment

The suite cannot read the deployment repository, so these are copied by hand into
`tests/integration/test_real_broker.py`. Check them when the deployment's `rabbitmq` service changes:

- `RABBITMQ_SERVER_ADDITIONAL_ERL_ARGS`: `-rabbitmq_management_agent disable_metrics_collector true -rabbitmq_prometheus return_per_object_metrics true`.
- The `rabbitmq_prometheus` plugin.
- `RABBITMQ_DEFAULT_QUEUE_TYPE=quorum` and `RABBITMQ_DEFAULT_VHOST=/`. The queue type has no effect on RabbitMQ
  4.4.0 (the queue came up classic), so a test that needs a quorum queue declares `x-queue-type: quorum` itself.

## Reading queue counts

`rabbitmqctl list_queues` reads quorum-queue counters that refresh every few seconds, so right after a
publish or a peek it can lag. The tests read a count with a passive `queue_declare` on a connection of
their own.
