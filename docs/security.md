# Security and publication boundary

The public repository contains source code, synthetic configuration, the promoted producer
contracts and their generated bindings, and tests. It must remain free of credential values,
live non-public network locations, identifiable customer records, operational event evidence,
and private response procedures.

## Access

- Use monitoring-only RabbitMQ and database accounts.
- Prefer `<NAME>_FILE` variables and narrowly readable files over direct secret variables.
- Run Docker commands only against the intended Compose context.
- Keep default development and validation commands credential-free and offline from live
  infrastructure.

## Output handling

Queue names, counts, container topology, database statistics, logs, and peeked messages can be
sensitive even when the command does not mutate the target. Review output locally, retain it only
as long as necessary, and sanitize any diagnostic shared outside the authorized operator group.
Never attach raw command output to this public repository.

## Command safety classes

`groovemap-check-errors`, `groovemap-check-queues`, `groovemap-monitor-queues`,
`groovemap-healthcheck`, and `groovemap-system-monitor` are observational. Their reads can still
expose topology, counts, process arguments, and log excerpts. `groovemap-debug-message` is
stateful. Changes state: gets and requeues one message, which can change delivery order. It gets one delivery and requeues it before parsing, retaining the body but potentially
changing delivery order, and marking the message `redelivered=True` and, on quorum queues, raising
its `x-acquired-count` header (on RabbitMQ 4.3+ completed peeks do not count toward the quorum `delivery-limit`, but a peek
interrupted before its nack is a failed delivery and does; see the
[command reference](../groovemap_operations/README.md)). Avoid it on production queues whose consumers act on those marks. The peek logs in to the broker: off this machine it uses TLS with the certificate and host name checked, refuses a plain-text login to a non-loopback host unless `RABBITMQ_ALLOW_PLAINTEXT=true`, and never puts the password on a command line. None of the six commands purges a queue, acknowledges a delivery,
changes a database, restarts a service, or edits deployment configuration.

## Log masking

`check-errors`, `system-monitor` and the queue error text mask credentials in log lines they print. Masking is best
effort, not a guarantee. It covers:

- URL userinfo (`scheme://user:password@host`, `scheme://token@host`), up to the last `@` before the path
- `Authorization:` and `Cookie:` / `Set-Cookie:` header values, whole, whatever the scheme (Bearer, Basic, ApiKey,
  Discogs, OAuth), and bare `Bearer` / `Basic` tokens and JWTs (`eyJ...`)
- `password`, `passwd`, `pwd`, `pass`, `passphrase`, `token`, `secret`, `*_auth` and `*_key` names (`api_key`,
  `private_key`, `client_secret`, `NEO4J_AUTH`, `aws_secret_access_key`) written as `name=value`, `name: value`,
  `name => value` or `name := value`, quoted (including escaped quotes, `b"x"`, triple quotes and JSON inside a
  string) or not
- `--password value` style command-line flags, `pass 'value'` pairs, and upper-case `PGPASSWORD value` names
  followed by a space

Ordinary lines such as `routing_key=artists` or `password authentication failed for user "x"` are left alone.

Not masked: `-pVALUE` attached flags, multi-line PEM blocks, prompts like `Password for user x: y`, a password
with an unencoded `/` inside a URL, and any value with no label.

Treat output as sensitive before pasting it elsewhere.

## Repository checks

`just public-boundary-check` verifies that every packaged CLI is documented, the public API is
named, diagrams use Mermaid, configuration examples use reserved synthetic values, and common
private-artifact patterns are absent. `just secret-scan` scans both history and the working tree
with redaction enabled. Both run as part of `just check`.
