"""Retry private-object removal independently of Telegram message delivery."""

import asyncio
import time

from sw_bot.interfaces.telegram.observability.metrics import WorkerMetrics
from sw_bot.observability.utils import exception_fields


async def run_cleanup(services, logger, metrics: WorkerMetrics | None = None):
    """Keep durable deletion records retryable after failures and bot restarts."""
    while True:
        try:
            await services.attachments.cleanup_deleted(limit=20)
        except Exception as exc:  # pylint: disable=broad-except
            if metrics is not None:
                metrics.observe("attachment_cleanup")
            await logger.aerror("attachment cleanup iteration failed", **exception_fields(exc))
        else:
            if metrics is not None:
                metrics.observe("attachment_cleanup", timestamp=time.time())
        await asyncio.sleep(300)
