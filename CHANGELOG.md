# Changelog

All notable changes to the GrooveMap operations toolkit will be documented here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this
project uses Semantic Versioning.

## Unreleased

- Extract the operator CLI release unit from the GrooveMap monorepo.
- Read deployment names from the environment instead of assuming the reference deployment on
  the Docker host: `RABBITMQ_HOST`, `RABBITMQ_PORT` and `RABBITMQ_VHOST` for
  `groovemap-debug-message`; `NEO4J_CONTAINER` and `POSTGRES_CONTAINER` for
  `groovemap-system-monitor`; and `GROOVEMAP_SERVICES` for the log scans of
  `groovemap-check-errors` and `groovemap-system-monitor`.
