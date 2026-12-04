"""Metrics for update processing and the bot's outgoing API calls."""

from dataclasses import dataclass

from opentelemetry import metrics
from opentelemetry.metrics import Counter, Histogram, UpDownCounter, _Gauge

_DURATION_BUCKETS = [0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120]


@dataclass(frozen=True)
class TelegramMetrics:
    """Measure update handling by the bounded update type and outcome."""

    update_processing_duration: Histogram
    updates_finished: Counter
    inflight_updates: UpDownCounter
    api_requests: Counter
    api_request_duration: Histogram


@dataclass(frozen=True)
class WorkerMetrics:
    """Track background loop progress without including an outbox item or storage key."""

    iterations: Counter
    last_success: _Gauge

    def observe(self, worker: str, *, timestamp: float | None = None) -> None:
        """Record one iteration and update its liveness timestamp after success."""
        self.iterations.add(1, {"worker": worker, "outcome": "error" if timestamp is None else "success"})
        if timestamp is not None:
            self.last_success.set(timestamp, {"worker": worker})


@dataclass(frozen=True)
class Metrics:
    """Hold the metric instruments available to the bot process."""

    telegram: TelegramMetrics
    workers: WorkerMetrics


def setup_metrics() -> Metrics:
    """Register instruments before constructing the dispatcher and Telegram client."""
    meter = metrics.get_meter(__name__)
    return Metrics(
        telegram=TelegramMetrics(
            update_processing_duration=meter.create_histogram(
                "sw_telegram_update_duration",
                "s",
                "Telegram update handler duration",
                explicit_bucket_boundaries_advisory=_DURATION_BUCKETS,
            ),
            updates_finished=meter.create_counter("sw_telegram_updates", "1", "Handled Telegram updates"),
            inflight_updates=meter.create_up_down_counter(
                "sw_telegram_updates_in_flight", "1", "Telegram updates currently being handled"
            ),
            api_requests=meter.create_counter("sw_telegram_api_requests", "1", "Outgoing Telegram Bot API calls"),
            api_request_duration=meter.create_histogram(
                "sw_telegram_api_request_duration",
                "s",
                "Telegram Bot API call duration",
                explicit_bucket_boundaries_advisory=_DURATION_BUCKETS,
            ),
        ),
        workers=WorkerMetrics(
            iterations=meter.create_counter("sw_bot_worker_iterations", "1", "Background worker loop iterations"),
            last_success=meter.create_gauge(
                "sw_bot_worker_last_success", "s", "Unix time of the last successful background worker iteration"
            ),
        ),
    )
