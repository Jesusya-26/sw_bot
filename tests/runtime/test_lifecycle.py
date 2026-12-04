"""Process resources are released on success, errors and cancellation."""

import asyncio
import logging
import unittest
from unittest.mock import AsyncMock, Mock, patch

from sw_bot.bootstrap.runtime import Runtime, runtime_lifespan
from sw_bot.observability.config import LoggingConfig, ObservabilityConfig
from tests.business.documents import MemoryDocumentStore


class RuntimeLifecycleTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = Mock(shutdown=AsyncMock())
        self.runtime = Runtime(connection_manager=self.manager, logger=Mock(), documents=MemoryDocumentStore())
        self.observability = ObservabilityConfig(logging=LoggingConfig())
        self.logging_patch = patch("sw_bot.bootstrap.runtime.configure_logging")
        self.configure_logging = self.logging_patch.start()
        self.addCleanup(self.logging_patch.stop)

    async def test_normal_exit_closes_telemetry_and_database(self):
        with patch("sw_bot.bootstrap.runtime.OpenTelemetryAgent") as telemetry:
            async with runtime_lifespan(self.runtime, self.observability, service_name="test") as runtime:
                self.assertIs(self.runtime, runtime)
                self.manager.shutdown.assert_not_awaited()
            telemetry.return_value.shutdown.assert_called_once()
        self.manager.shutdown.assert_awaited_once()

    async def test_body_error_is_preserved_and_resources_are_closed(self):
        failure = ValueError("application failed")
        with patch("sw_bot.bootstrap.runtime.OpenTelemetryAgent") as telemetry:
            with self.assertRaises(ValueError) as raised:
                async with runtime_lifespan(self.runtime, self.observability, service_name="test"):
                    raise failure
            telemetry.return_value.shutdown.assert_called_once()
        self.assertIs(failure, raised.exception)
        self.manager.shutdown.assert_awaited_once()

    async def test_cancellation_still_releases_resources(self):
        with patch("sw_bot.bootstrap.runtime.OpenTelemetryAgent") as telemetry:
            with self.assertRaises(asyncio.CancelledError):
                async with runtime_lifespan(self.runtime, self.observability, service_name="test"):
                    raise asyncio.CancelledError()
            telemetry.return_value.shutdown.assert_called_once()
        self.manager.shutdown.assert_awaited_once()

    async def test_startup_failure_still_closes_database(self):
        with patch("sw_bot.bootstrap.runtime.OpenTelemetryAgent", side_effect=RuntimeError("startup failed")):
            with self.assertRaisesRegex(RuntimeError, "startup failed"):
                async with runtime_lifespan(self.runtime, self.observability, service_name="test"):
                    self.fail("Startup failure must prevent application startup")
        self.manager.shutdown.assert_awaited_once()

    async def test_storage_startup_failure_closes_its_pool_and_prevents_serving(self):
        documents = Mock(initialize=AsyncMock(side_effect=RuntimeError("storage unavailable")), aclose=AsyncMock())
        runtime = Runtime(connection_manager=self.manager, logger=Mock(), documents=documents)
        with patch("sw_bot.bootstrap.runtime.OpenTelemetryAgent") as telemetry:
            with self.assertRaisesRegex(RuntimeError, "storage unavailable"):
                async with runtime_lifespan(runtime, self.observability, service_name="test"):
                    self.fail("Storage failure must prevent serving requests")
            telemetry.return_value.shutdown.assert_called_once()
        documents.aclose.assert_awaited_once()
        self.manager.shutdown.assert_awaited_once()

    async def test_telemetry_shutdown_failure_does_not_skip_database_cleanup(self):
        with patch("sw_bot.bootstrap.runtime.OpenTelemetryAgent") as telemetry:
            telemetry.return_value.shutdown.side_effect = RuntimeError("telemetry shutdown failed")
            with self.assertRaisesRegex(RuntimeError, "telemetry shutdown failed"):
                async with runtime_lifespan(self.runtime, self.observability, service_name="test"):
                    pass
        self.manager.shutdown.assert_awaited_once()

    async def test_runtime_closes_only_handlers_it_created(self):
        root_logger = logging.getLogger()
        existing_handler = logging.NullHandler()
        created_handler = logging.NullHandler()
        root_logger.addHandler(existing_handler)
        self.addCleanup(root_logger.removeHandler, existing_handler)
        self.addCleanup(existing_handler.close)
        self.configure_logging.side_effect = lambda *args, **kwargs: root_logger.addHandler(created_handler)
        with (
            patch("sw_bot.bootstrap.runtime.OpenTelemetryAgent"),
            patch.object(existing_handler, "close") as close_existing,
            patch.object(created_handler, "close") as close_created,
        ):
            async with runtime_lifespan(self.runtime, self.observability, service_name="test"):
                self.assertIn(created_handler, root_logger.handlers)
            close_created.assert_called_once()
            close_existing.assert_not_called()
        self.assertNotIn(created_handler, root_logger.handlers)
        self.assertIn(existing_handler, root_logger.handlers)


if __name__ == "__main__":
    unittest.main()
