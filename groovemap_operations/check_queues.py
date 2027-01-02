#!/usr/bin/env python3
"""Check RabbitMQ queue status for all consumer services."""

import sys
import time

import requests

from groovemap_operations import queue_metrics
from groovemap_operations._cli import build_parser, interruptible
from groovemap_operations._deployment import ConfigurationError
from groovemap_operations._transport import describe_error


def _format_rate(rate: float | None) -> str:
    return "n/a" if rate is None else f"{rate:.2f} msg/s"


def _error(*lines: str) -> int:
    for line in lines:
        print(line, file=sys.stderr)
    return 1


def check_rabbitmq_queues(interval: float | None = None) -> int:
    """Check the status of all consumer queues in RabbitMQ.

    Returns 0 when the endpoint was read (even with no matching queues) and 1 when it could
    not be, so an unreachable broker is never mistaken for a healthy one. ``interval`` defaults
    to ``RABBITMQ_SAMPLE_INTERVAL``, which raises ``ConfigurationError`` when it is invalid.
    """
    base_url = queue_metrics.prometheus_url()
    if interval is None:
        interval = queue_metrics.sample_interval()

    try:
        first = queue_metrics.fetch_queue_metrics(base_url)
        if not first:
            print("No consumer queues found!")
            return 0

        started = time.monotonic()
        time.sleep(interval)
        data = queue_metrics.fetch_queue_metrics(base_url)
        rates = queue_metrics.queue_rates(first, data, time.monotonic() - started)
        lookup_error: str | None = None
        try:
            connections = queue_metrics.consumer_connections()
        except queue_metrics.ConsumerLookupError as error:
            connections, lookup_error = None, str(error)

        if not data:
            print("No consumer queues found!")
            return 0

        print("Consumer Queue Status:")
        print("=" * 80)

        for queue in data:
            name = queue["name"]
            consumers = queue["consumers"]

            print(f"\nQueue: {name}")
            print(f"  Total Messages: {queue['messages']}")
            print(f"  Ready Messages: {queue['messages_ready']}")
            print(f"  Unacked Messages: {queue['messages_unacknowledged']}")
            print(f"  Active Consumers: {consumers}")

            queue_rate = rates.get((queue["vhost"], name))
            if queue_rate:
                print(f"  Ack Rate: {_format_rate(queue_rate['ack'])}")
                print(f"  Publish Rate: {_format_rate(queue_rate['publish'])}")

            if consumers > 0:
                print("  Consumer Details:")
                if connections is None:
                    container = queue_metrics.broker_container()
                    print(f"    Unavailable: could not read consumers from broker container '{container}': {lookup_error}")
                    if any(text in (lookup_error or "").lower() for text in ("no such container", "is not running")):
                        print("    Set RABBITMQ_CONTAINER to the broker's container name.")
                    continue
                for consumer in connections.get(name, []):
                    print(f"    - Tag: {consumer['consumer_tag']}")
                    print(f"      Connection: {consumer['connection_name']}")

    except queue_metrics.NotMetricsError:
        return _error(
            f"Error: HTTP 200 from {queue_metrics.display_endpoint(base_url)}, but the body is not Prometheus metrics",
            "\nA proxy sign-in page or the wrong port gives this. Check RABBITMQ_PROMETHEUS_URL.",
        )
    except requests.ConnectionError:
        return _error(
            f"Error: Could not connect to RabbitMQ Prometheus endpoint at {queue_metrics.display_endpoint(base_url)}",
            "\nMake sure:",
            "1. RabbitMQ is running (docker compose up -d)",
            "2. The rabbitmq_prometheus plugin is enabled",
            "3. Port 15692 is accessible (or set RABBITMQ_PROMETHEUS_URL)",
        )
    except requests.HTTPError as e:
        # requests types `HTTPError.response` as optional — it is unset when the error
        # is raised without a response attached.
        status = e.response.status_code if e.response is not None else "unknown"
        return _error(f"Error: HTTP {status} from RabbitMQ Prometheus endpoint")
    except requests.RequestException as e:
        # Any other request failure: an unsupported or missing scheme (InvalidSchema,
        # MissingSchema), a malformed URL (InvalidURL), a timeout. requests puts the full
        # URL, credentials included, in these messages, so `e` is never printed; only the
        # error type and the credential-free endpoint are.
        return _error(
            f"Error: request to RabbitMQ Prometheus endpoint at {queue_metrics.display_endpoint(base_url)} failed ({type(e).__name__})",
            "\nMake sure RABBITMQ_PROMETHEUS_URL is an http:// or https:// URL "
            f"(default {queue_metrics.DEFAULT_PROMETHEUS_URL}) and the endpoint is reachable.",
        )
    except Exception as e:
        return _error(f"Unexpected error: {queue_metrics.redact_url_credentials(describe_error(e), base_url)}")
    return 0


@interruptible
def main() -> None:
    """Run the queue check CLI; exit 2 on an invalid setting (interval or container name), 1 when the endpoint could not be read, 130 on Ctrl+C."""
    build_parser("groovemap-check-queues", "Report the status of every consumer queue; exits 1 when the broker cannot be read.").parse_args()
    try:
        # Read before the first sample: a bad setting is a usage error, not a broker failure.
        interval = queue_metrics.sample_interval()
        queue_metrics.broker_container()
    except ConfigurationError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(2)
    sys.exit(check_rabbitmq_queues(interval))


if __name__ == "__main__":
    main()
