# Configuration

The tools read configuration from the environment. Examples use reserved synthetic domains and
placeholder secret-file paths; this repository does not contain a deployable environment.

| Variable | Used by | Default | Meaning |
| --- | --- | --- | --- |
| `RABBITMQ_PROMETHEUS_URL` | queue check, queue monitor, system monitor | `http://localhost:15692` | rabbitmq_prometheus base URL; `/metrics/detailed` is read without credentials. |
| `RABBITMQ_CONTAINER` | queue check | `groovemap-rabbitmq` | Broker container used for `docker exec rabbitmqctl` to list consumer connection names. Checked like the other container names; an invalid one is a usage error (exit status 2). |
| `RABBITMQ_SAMPLE_INTERVAL` | queue check | `5` | Seconds between the two samples used for publish and ack rates, a number from 1 to 3600; any other value is an error (exit status 2). |
| `RABBITMQ_HOST` | debug message | `localhost` | AMQP broker host. |
| `RABBITMQ_PORT` | debug message | `5672` (`5671` with TLS) | AMQP broker port, an integer from 1 to 65535; any other value is an error (exit status 2). |
| `RABBITMQ_TLS` | debug message | on except for loopback hosts | `true` or `false`. TLS always checks the certificate chain and the host name. `false` to a host that is not loopback is refused unless `RABBITMQ_ALLOW_PLAINTEXT=true`. |
| `RABBITMQ_TLS_CA_FILE` | debug message | unset (system trust store) | PEM file holding the private CA that signed the broker's certificate. |
| `RABBITMQ_ALLOW_PLAINTEXT` | debug message | unset | `true` allows a plain-text login to a non-loopback host, for a private network you trust. The password would cross it unencrypted. |
| `RABBITMQ_VHOST` | debug message | `/` | AMQP virtual host that holds the consumer queues. |
| `RABBITMQ_USERNAME` | debug message | `groovemap` | Least-privileged AMQP account. |
| `RABBITMQ_PASSWORD_FILE` | debug message | unset | File containing the password; preferred. |
| `RABBITMQ_PASSWORD` | debug message | empty | Direct fallback when no file variable is set. |
| `NEO4J_CONTAINER` | system monitor | `groovemap-neo4j` | Container used for `docker exec cypher-shell`. |
| `NEO4J_USERNAME` | system monitor | `neo4j` | Neo4j read-only account passed into the container. |
| `NEO4J_PASSWORD_FILE` | system monitor | unset | File containing the Neo4j password; preferred. |
| `NEO4J_PASSWORD` | system monitor | empty | Direct fallback when no file variable is set. |
| `POSTGRES_CONTAINER` | system monitor | `groovemap-postgres` | Container used for `docker exec psql`. |
| `POSTGRES_USERNAME` | system monitor | `groovemap` | PostgreSQL statistics account. |
| `POSTGRES_DATABASE` | system monitor | `groovemap` | Database inspected by the statistics query. |
| `DISCOGS_EXCHANGE_PREFIX` | queue naming | `groovemap-discogs` | Discogs exchange/queue namespace. |
| `MUSICBRAINZ_EXCHANGE_PREFIX` | queue naming | `groovemap-musicbrainz` | MusicBrainz exchange/queue namespace. |
| `GROOVEMAP_SERVICES` | error check, system monitor | `extractor-discogs`, `extractor-musicbrainz`, `graphinator`, `tableinator`, `brainzgraphinator`, `brainztableinator` | Compose services whose logs are scanned, separated by commas or whitespace. |
| `COMPOSE_FILE` | error check, system monitor (read by Docker Compose) | unset | Deployment Compose file; needed only when the command does not run from the Compose project directory. |
| `COMPOSE_PROJECT_NAME` | error check, system monitor (read by Docker Compose) | the Compose file's `name:`, else its directory name | Set it with `COMPOSE_FILE` when the deployment uses another project name. |

The queue tools do not read the RabbitMQ management API, so `RABBITMQ_URL` and management
credentials are not used by them. `groovemap-debug-message` does not read
`RABBITMQ_PROMETHEUS_URL`: it connects to AMQP at `RABBITMQ_HOST`:`RABBITMQ_PORT` in
`RABBITMQ_VHOST`, prints that endpoint, and works from any host that can reach the broker. On loopback it speaks plain AMQP. For any
other host it uses TLS (port 5671 unless `RABBITMQ_PORT` is set) and verifies the certificate
and the host name, so a remote login never crosses the network in clear unless
`RABBITMQ_ALLOW_PLAINTEXT=true` says the network is private. The password goes to the broker
over that connection only and is never on a command line.
With `RABBITMQ_TLS_CA_FILE`, Python's strict checking refuses a private CA certificate without `keyUsage` including `keyCertSign`, and a server certificate without an `authorityKeyIdentifier`. Create them with
`openssl req -x509 ... -addext "keyUsage=critical,keyCertSign,cRLSign"` for the CA and `openssl x509 -req ... -extfile ext.cnf` for the server, where `ext.cnf` holds `subjectAltName=DNS:<host>`, `authorityKeyIdentifier=keyid` and `subjectKeyIdentifier=hash`.
This repository does not publish a live broker address. Prefix overrides are read when the
catalog adapter is imported, so set them before starting a command.

The defaults are the reference deployment's names. A deployment whose containers or services
are named differently (for example Compose's generated `<project>-postgres-1`) sets
`NEO4J_CONTAINER`, `POSTGRES_CONTAINER`, and `GROOVEMAP_SERVICES` to match. Every container setting
(`RABBITMQ_CONTAINER`, `NEO4J_CONTAINER`, `POSTGRES_CONTAINER`) goes through one check, and the
refusal names the variable but does not print the value. Container and
service names must start with a letter or digit and contain only letters, digits, `_`, `.`,
and `-`; a value such as `--privileged` is refused rather than passed to Docker. An unset or
empty variable uses the default.

## Synthetic example

The tracked [example file](../examples/toolkit.env.example) is deliberately non-deployable. To
prepare a private operator environment, copy it outside the repository and replace values there:

```bash
toolkit=/path/to/operations-toolkit   # this checkout
cd /path/to/deployment                # the deployment's Compose project directory
set -a
source /path/to/private/toolkit.env
set +a
uv run --project "$toolkit" groovemap-check-queues
```

Do not commit the copied file or secret-file contents.
