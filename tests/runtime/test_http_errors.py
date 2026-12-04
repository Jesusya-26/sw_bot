"""Error response codes agree with metrics and tracing attributes."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from opentelemetry.semconv.attributes import http_attributes
from starlette.exceptions import HTTPException

from sw_bot.application.errors import CharacterNotFoundError, CharacterUnavailableError, UnknownActorError
from sw_bot.application.ports.documents import DocumentNotFoundError, DocumentStorageError
from sw_bot.interfaces.http.exceptions.mapper import ExceptionMapper
from sw_bot.interfaces.http.exceptions.registration import register_exceptions
from sw_bot.interfaces.http.middlewares.exception_handler import ExceptionHandlerMiddleware
from sw_bot.interfaces.http.observability.utils import URLsMapper


class HTTPErrorStatusTests(unittest.IsolatedAsyncioTestCase):
    async def test_unexpected_mini_app_failure_explains_how_to_retry(self):
        """Return safe Russian recovery copy even when the API runs in debug mode."""
        middleware = ExceptionHandlerMiddleware(
            Mock(),
            debug=True,
            exception_mapper=ExceptionMapper(),
            urls_mapper=URLsMapper(),
            errors_metric=Mock(),
        )
        request = Mock(method="GET", url=SimpleNamespace(path="/app/player/account", query=""))
        with patch(
            "sw_bot.interfaces.http.middlewares.exception_handler.logger_dep.from_request",
            return_value=Mock(aerror=AsyncMock(), aexception=AsyncMock()),
        ):
            response = await middleware.dispatch(request, AsyncMock(side_effect=RuntimeError("internal detail")))

        self.assertEqual(500, response.status_code)
        self.assertEqual("private, no-store", response.headers["cache-control"])
        self.assertIn("Попробуй", response.body.decode())
        self.assertNotIn("internal detail", response.body.decode())

    async def test_error_metrics_and_span_use_the_response_status(self):
        mapper = ExceptionMapper()
        register_exceptions(mapper)
        cases = (
            (UnknownActorError(), 403),
            (CharacterNotFoundError(17), 404),
            (CharacterUnavailableError(17), 409),
            (DocumentNotFoundError(), 404),
            (DocumentStorageError(), 503),
            (HTTPException(418, "teapot"), 418),
            (RuntimeError("internal failure"), 500),
        )
        for debug in (False, True):
            for error, expected_status in cases:
                with self.subTest(debug=debug, error=type(error).__name__):
                    metric = Mock()
                    span = Mock()
                    logger = Mock(aerror=AsyncMock(), aexception=AsyncMock())
                    request = Mock(method="GET", url=SimpleNamespace(path="/api/characters/17", query=""))
                    middleware = ExceptionHandlerMiddleware(
                        Mock(),
                        debug=debug,
                        exception_mapper=mapper,
                        urls_mapper=URLsMapper(),
                        errors_metric=metric,
                    )
                    with (
                        patch(
                            "sw_bot.interfaces.http.middlewares.exception_handler.logger_dep.from_request",
                            return_value=logger,
                        ),
                        patch(
                            "sw_bot.interfaces.http.middlewares.exception_handler.trace.get_current_span",
                            return_value=span,
                        ),
                    ):
                        response = await middleware.dispatch(request, AsyncMock(side_effect=error))

                    self.assertEqual(expected_status, response.status_code)
                    self.assertEqual(
                        expected_status,
                        metric.add.call_args.args[1]["status_code"],
                    )
                    self.assertEqual(
                        expected_status,
                        span.set_attributes.call_args.args[0][http_attributes.HTTP_RESPONSE_STATUS_CODE],
                    )


if __name__ == "__main__":
    unittest.main()
