"""Verify bounded telemetry labels and rotation-friendly structured logs."""

import asyncio
import io
import json
import logging
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import structlog
from aiogram.exceptions import TelegramRetryAfter
from aiogram.methods import GetUpdates
from aiogram.types import Update
from fastapi import FastAPI, Request
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from starlette.responses import Response

from sw_bot.interfaces.http.middlewares.observability import ObservabilityMiddleware as HttpMiddleware
from sw_bot.interfaces.http.observability.utils import URLsMapper
from sw_bot.interfaces.telegram.middlewares.observability import ObservabilityMiddleware as TelegramMiddleware
from sw_bot.interfaces.telegram.observability.client import TelegramClientTelemetry
from sw_bot.observability.config import FileLogger, LoggingConfig
from sw_bot.observability.logging import configure_logging


class ObservabilityTests(unittest.IsolatedAsyncioTestCase):
    async def test_http_traceparent_is_scoped_and_uses_route_template(self):
        """Join a W3C trace without leaking the parent or request data into a following request."""
        app = FastAPI()

        @app.get("/app/test/{record_id}")
        async def route(record_id: int):
            """Declare a dynamic route representing user-specific resource IDs."""
            return record_id

        routes = URLsMapper()
        routes.add_routes(app.routes)
        middleware = HttpMiddleware(app, Mock(), routes)
        logger = Mock(ainfo=AsyncMock(), adebug=AsyncMock())
        logger.bind.return_value = logger
        provider = TracerProvider(shutdown_on_exit=False)
        self.addCleanup(provider.shutdown)
        exporter = InMemorySpanExporter()
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        trace_id = "1234567890abcdef1234567890abcdef"
        parent_id = "1234567890abcdef"
        scope = {
            "type": "http",
            "method": "GET",
            "path": "/app/test/367",
            "query_string": b"key=private-data",
            "app": app,
        }
        with (
            patch("sw_bot.interfaces.http.middlewares.observability._tracer", provider.get_tracer(__name__)),
            patch("sw_bot.interfaces.http.middlewares.observability.logger_dep.from_request", return_value=logger),
        ):
            request = Request(scope | {"headers": [(b"traceparent", f"00-{trace_id}-{parent_id}-01".encode())]})
            first = await middleware.dispatch(request, AsyncMock(return_value=Response(status_code=200)))
            self.assertFalse(trace.get_current_span().get_span_context().is_valid)
            second = await middleware.dispatch(
                Request(scope | {"headers": []}), AsyncMock(return_value=Response(status_code=200))
            )
        self.assertEqual(trace_id, first.headers["x-trace-id"])
        self.assertNotEqual(trace_id, second.headers["x-trace-id"])
        span, next_span = exporter.get_finished_spans()
        self.assertEqual(int(parent_id, 16), span.parent.span_id)
        self.assertIsNone(next_span.parent)
        self.assertEqual("GET /app/test/{record_id}", span.name)
        self.assertNotIn("367", str(span.attributes))
        self.assertNotIn("private-data", str(span.attributes))

    async def test_unmatched_http_paths_share_one_series_and_cleanup_after_cancel(self):
        """Do not record raw path or query values, including on cancellation."""
        app = FastAPI()
        request = Request(
            {
                "type": "http",
                "method": "GET",
                "path": "/api/private-123",
                "query_string": b"access_key=private-456",
                "headers": [],
                "app": app,
            }
        )
        logger = Mock()
        logger.bind.return_value = logger
        logger.ainfo = AsyncMock()
        logger.adebug = AsyncMock()
        instruments = Mock()
        middleware = HttpMiddleware(app, instruments, URLsMapper())
        with patch("sw_bot.interfaces.http.middlewares.observability.logger_dep.from_request", return_value=logger):
            await middleware.dispatch(request, AsyncMock(return_value=Response(status_code=404)))
            with self.assertRaises(asyncio.CancelledError):
                await middleware.dispatch(request, AsyncMock(side_effect=asyncio.CancelledError))
        observed = (
            instruments.http.requests_finished.add.call_args_list,
            instruments.http.request_processing_duration.record.call_args_list,
            logger.bind.call_args_list,
            logger.ainfo.call_args_list,
        )
        self.assertIn("unmatched", str(observed))
        self.assertNotIn("private-123", str(observed))
        self.assertNotIn("private-456", str(observed))
        self.assertEqual([1, -1, 1, -1], [c.args[0] for c in instruments.http.inflight_requests.add.call_args_list])

    async def test_bot_failed_updates_omit_user_and_chat_from_metrics(self):
        """Count a failed update by kind and outcome without actor identifiers."""
        logger = Mock()
        logger.bind.return_value = logger
        logger.ainfo = AsyncMock()
        logger.adebug = AsyncMock()
        logger.aerror = AsyncMock()
        instruments = Mock()
        middleware = TelegramMiddleware(logger, instruments)
        update = Update.model_validate(
            {
                "update_id": 123,
                "message": {
                    "message_id": 1,
                    "date": 1700000000,
                    "chat": {"type": "private", "id": 91332453},
                    "from": {"id": 91332453, "is_bot": False, "first_name": "Test"},
                    "text": "private input",
                },
            }
        )
        with self.assertRaises(ValueError):
            await middleware(AsyncMock(side_effect=ValueError("private input")), update, {})
        instruments.telegram.updates_finished.add.assert_called_once_with(
            1,
            {"update_type": "message", "outcome": "error"},
        )
        self.assertNotIn("91332453", str(instruments.mock_calls))
        self.assertNotIn("private input", str(logger.mock_calls))

    async def test_bot_client_counts_rate_limits_before_reraising(self):
        """Report Telegram retries with a fixed result and method pair."""
        instruments = Mock()
        middleware = TelegramClientTelemetry(instruments)
        operation = GetUpdates(timeout=30)
        failure = TelegramRetryAfter(method=operation, retry_after=3, message="private payload")
        with self.assertRaises(TelegramRetryAfter) as raised:
            await middleware(AsyncMock(side_effect=failure), Mock(), operation)
        self.assertIs(failure, raised.exception)
        instruments.api_requests.add.assert_called_once_with(1, {"method": "getUpdates", "outcome": "rate_limited"})
        self.assertNotIn("private payload", str(instruments.mock_calls))


class LoggingTests(unittest.TestCase):
    def setUp(self):
        """Restore process logging configuration after each test."""
        root = logging.getLogger()
        previous = set(root.handlers)
        level = root.level
        configuration = structlog.get_config()

        def restore():
            """Release test handlers and reset the logger processors."""
            for handler in set(root.handlers) - previous:
                root.removeHandler(handler)
                handler.close()
            root.setLevel(level)
            structlog.configure(**configuration)

        self.addCleanup(restore)

    def test_json_stderr_correlates_library_logs_and_redacts_telegram_tokens(self):
        """Format both structured and regular logger events without exposing a token."""
        stderr = io.StringIO()
        token = "123456789:ABCDEF0123456789_stub_for_unit_test"
        with patch("sw_bot.observability.logging.sys.stderr", stderr):
            logger = configure_logging(
                LoggingConfig(stderr_level="INFO", stderr_format="json"), True, service_name="test-console"
            )
        with structlog.contextvars.bound_contextvars(request_id="stub-request"):
            logger.info("Отправка", status_code=200)
            logging.getLogger("aiogram.test").warning("POST https://api.telegram.org/bot%s/getUpdates", token)
        lines = [json.loads(line) for line in stderr.getvalue().splitlines()]
        self.assertEqual(["test-console", "test-console"], [line["service"] for line in lines])
        self.assertEqual(["stub-request", "stub-request"], [line["request_id"] for line in lines])
        self.assertEqual(200, lines[0]["status_code"])
        self.assertIn("bot[REDACTED]/getUpdates", lines[1]["event"])
        self.assertNotIn(token, stderr.getvalue())

    @unittest.skipIf(os.name == "nt", "WatchedFileHandler is intended for POSIX rename rotation")
    def test_file_sink_reopens_after_logrotate_renames_file(self):
        """Subsequent records go to the replacement path and retain their JSON fields."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "application.jsonl"
            rotated = path.with_suffix(".jsonl.1")
            stderr = io.StringIO()
            root = logging.getLogger()
            previous = set(root.handlers)
            level = root.level
            try:
                with patch("sw_bot.observability.logging.sys.stderr", stderr):
                    logger = configure_logging(
                        LoggingConfig(stderr_level="INFO", stderr_format="json", files=[FileLogger(str(path), "INFO")]),
                        tracing_enabled=True,
                        service_name="test-rotation",
                    )
                logger.info("before rotation", status_code=200)
                path.rename(rotated)
                path.touch()
                logger.info("after rotation", status_code=204)
                self.assertEqual("before rotation", json.loads(rotated.read_text("utf-8"))["event"])
                self.assertEqual(204, json.loads(path.read_text("utf-8"))["status_code"])
                lines = [json.loads(line) for line in stderr.getvalue().splitlines()]
                self.assertEqual(["before rotation", "after rotation"], [line["event"] for line in lines])
                self.assertEqual("test-rotation", lines[0]["service"])
            finally:
                for handler in set(root.handlers) - previous:
                    root.removeHandler(handler)
                    handler.close()
                root.setLevel(level)
