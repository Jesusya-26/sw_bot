"""Storage cleanup survives provider failures and stops with the bot runtime."""

import asyncio
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from sw_bot.application.ports.documents import DocumentStorageError
from sw_bot.interfaces.telegram.attachments_worker import run_cleanup


class AttachmentWorkerTests(IsolatedAsyncioTestCase):
    async def test_retry_iteration_and_cancellation(self):
        """Report a failed iteration and then record a successful retry."""
        cleanup = AsyncMock(side_effect=[DocumentStorageError(), 2])
        logger = SimpleNamespace(aerror=AsyncMock())
        metrics = Mock()
        services = SimpleNamespace(attachments=SimpleNamespace(cleanup_deleted=cleanup))
        with (
            patch(
                "sw_bot.interfaces.telegram.attachments_worker.asyncio.sleep",
                AsyncMock(side_effect=[None, asyncio.CancelledError]),
            ),
            patch("sw_bot.interfaces.telegram.attachments_worker.time.time", return_value=1700000000),
        ):
            with self.assertRaises(asyncio.CancelledError):
                await run_cleanup(services, logger, metrics)
        self.assertEqual(2, cleanup.await_count)
        logger.aerror.assert_awaited_once()
        self.assertEqual("attachment cleanup iteration failed", logger.aerror.call_args.args[0])
        self.assertTrue(logger.aerror.call_args.kwargs["exception.type"].endswith(".DocumentStorageError"))
        first, retry = metrics.observe.call_args_list
        self.assertEqual(("attachment_cleanup",), first.args)
        self.assertEqual({}, first.kwargs)
        self.assertEqual({"timestamp": 1700000000}, retry.kwargs)
