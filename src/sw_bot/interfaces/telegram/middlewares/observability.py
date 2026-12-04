"""Telegram update telemetry with bounded dimensions and safe trace context."""

import asyncio
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject, Update
from aiogram.types.update import UpdateTypeLookupError
from opentelemetry import trace
from structlog.contextvars import bound_contextvars
from structlog.stdlib import BoundLogger

from sw_bot.interfaces.telegram.observability.metrics import Metrics
from sw_bot.observability.utils import exception_fields

_tracer = trace.get_tracer(__name__)


class ObservabilityMiddleware(BaseMiddleware):  # pylint: disable=too-few-public-methods
    """Measure each update without recording chat IDs, user IDs or message content."""

    def __init__(self, logger: BoundLogger, metrics: Metrics) -> None:
        """Bind the logger and instruments for the update boundary."""
        self._logger = logger
        self._metrics = metrics.telegram

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        """Observe the handler and error response, including cancellations."""
        request_id = str(uuid.uuid4())
        update_type = _update_kind(event, data)
        logger = data.get("logger", self._logger).bind(request_id=request_id, update_type=update_type)
        data["logger"] = logger
        attributes = {"update_type": update_type}
        with (
            bound_contextvars(request_id=request_id, update_type=update_type),
            _tracer.start_as_current_span(
                f"telegram update {update_type}",
                kind=trace.SpanKind.CONSUMER,
                attributes={"telegram.update.type": update_type, "request.id": request_id},
                record_exception=False,
                set_status_on_exception=False,
            ) as span,
        ):
            start = time.monotonic()
            outcome = "error"
            self._metrics.inflight_updates.add(1, attributes)
            try:
                result = await handler(event, data)
                outcome = "error" if data.get("exception_handled") else "success"
            except asyncio.CancelledError:
                outcome = "cancelled"
                raise
            except Exception as exc:
                details = exception_fields(exc)
                span.add_event("exception", details)
                await logger.aerror("telegram update failed", **details)
                raise
            finally:
                duration = time.monotonic() - start
                self._metrics.inflight_updates.add(-1, attributes)
                labels = {**attributes, "outcome": outcome}
                self._metrics.updates_finished.add(1, labels)
                self._metrics.update_processing_duration.record(duration, labels)
                span.set_attribute("telegram.update.outcome", outcome)
                if outcome == "error":
                    span.set_status(trace.StatusCode.ERROR)
                await logger.ainfo("telegram update completed", outcome=outcome, duration_seconds=round(duration, 4))
        return result


def _update_kind(event: TelegramObject, data: dict[str, Any]) -> str:
    """Extract aiogram's declared event type or group unsupported updates as unknown."""
    update = event if isinstance(event, Update) else data.get("event_update")
    if isinstance(update, Update):
        try:
            return update.event_type
        except UpdateTypeLookupError:
            pass
    return "unknown"
