"""Metric instruments published on the API process collector endpoint."""

from dataclasses import dataclass

from opentelemetry import metrics
from opentelemetry.metrics import Counter, Histogram, UpDownCounter


@dataclass(frozen=True)
class HTTPMetrics:
    """Track response status, latency, exceptions and concurrent HTTP requests.

    Request dimensions are the normalized method and route template. Response
    status is recorded on completed requests. Only exception counts add a class.
    """

    request_processing_duration: Histogram
    requests_finished: Counter
    errors: Counter
    inflight_requests: UpDownCounter


@dataclass(frozen=True)
class Metrics:
    """Group API instruments for injection by the HTTP composition layer."""

    http: HTTPMetrics


def setup_metrics() -> Metrics:
    """Register latency buckets spanning low-latency reads and large uploads."""
    meter = metrics.get_meter(__name__)
    return Metrics(
        http=HTTPMetrics(
            request_processing_duration=meter.create_histogram(
                "sw_http_request_duration",
                "s",
                "HTTP handler duration",
                explicit_bucket_boundaries_advisory=[0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120],
            ),
            requests_finished=meter.create_counter("sw_http_requests", "1", "HTTP requests by response status"),
            errors=meter.create_counter("sw_http_request_errors", "1", "Exceptions handled during HTTP requests"),
            inflight_requests=meter.create_up_down_counter(
                "sw_http_requests_in_flight", "1", "HTTP requests currently being handled"
            ),
        )
    )
