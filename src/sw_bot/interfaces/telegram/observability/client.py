"""Observe Telegram client calls at the aiogram session boundary."""

import asyncio
import time

from aiogram.exceptions import TelegramAPIError, TelegramNetworkError, TelegramRetryAfter, TelegramServerError
from opentelemetry import trace

_tracer = trace.get_tracer(__name__)


class TelegramClientTelemetry:  # pylint: disable=too-few-public-methods
    """Measure polling and delivery using Bot API operation names, never URLs or payloads."""

    def __init__(self, metrics):
        """Bind the outbound instruments from the same meter as update handling."""
        self._metrics = metrics

    async def __call__(self, make_request, bot, method):
        """Observe each request and preserve aiogram's failure and retry semantics."""
        operation = method.__api_method__
        with _tracer.start_as_current_span(
            f"telegram API {operation}",
            kind=trace.SpanKind.CLIENT,
            attributes={"rpc.system": "telegram", "rpc.method": operation},
            record_exception=False,
            set_status_on_exception=False,
        ) as span:
            start = time.monotonic()
            outcome = "error"
            try:
                result = await make_request(bot, method)
                outcome = "success"
                return result
            except asyncio.CancelledError:
                outcome = "cancelled"
                raise
            except TelegramRetryAfter:
                outcome = "rate_limited"
                raise
            except TelegramNetworkError:
                outcome = "network_error"
                raise
            except TelegramServerError:
                outcome = "server_error"
                raise
            except TelegramAPIError:
                outcome = "api_error"
                raise
            finally:
                labels = {"method": operation, "outcome": outcome}
                self._metrics.api_requests.add(1, labels)
                self._metrics.api_request_duration.record(time.monotonic() - start, labels)
                span.set_attribute("telegram.api.outcome", outcome)
                if outcome not in ("success", "cancelled"):
                    span.set_status(trace.StatusCode.ERROR)
