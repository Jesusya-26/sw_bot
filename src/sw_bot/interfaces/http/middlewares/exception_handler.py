"""Exception handling middleware is defined here."""

import itertools
import traceback

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from opentelemetry import trace
from opentelemetry.metrics import Counter
from opentelemetry.semconv.attributes import http_attributes
from starlette.exceptions import HTTPException
from starlette.middleware.base import BaseHTTPMiddleware

from sw_bot.interfaces.http.dependencies import logger_dep
from sw_bot.interfaces.http.exceptions.mapper import ExceptionMapper
from sw_bot.interfaces.http.observability.utils import URLsMapper, request_method
from sw_bot.interfaces.http.web_http import PRIVATE, is_mini_app_path
from sw_bot.observability.utils import exception_fields


class ExceptionHandlerMiddleware(BaseHTTPMiddleware):  # pylint: disable=too-few-public-methods
    """Convert exceptions into mapped HTTP responses and record failures.

    If debug is activated in-app configuration, then stack trace is returned, otherwise only a generic error message.
    Message is sent to logger error stream anyway.
    """

    def __init__(
        self,
        app: FastAPI,
        *,
        debug: bool,
        exception_mapper: ExceptionMapper,
        urls_mapper: URLsMapper,
        errors_metric: Counter,
    ):  # pylint: disable=too-many-arguments
        """Bind the exception mapper and the logger used for failed requests."""
        super().__init__(app)
        self._debug = debug
        self._exception_mapper = exception_mapper
        self._urls_mapper = urls_mapper
        self._metric = errors_metric

    async def dispatch(self, request: Request, call_next):
        """Handle application errors at the HTTP boundary and log unexpected failures."""
        try:
            return await call_next(request)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            if isinstance(exc, HandlerNotFoundError) and exc.__cause__ is not None:
                exc = exc.__cause__

            status_code = self._exception_mapper.get_status_code(exc)
            cause = exc.__cause__ if isinstance(exc, HTTPException) and exc.__cause__ is not None else exc
            method = request_method(request)

            self._metric.add(
                1,
                {
                    "method": method,
                    "route": self._urls_mapper.map(method, request.url.path),
                    "error_type": type(cause).__qualname__,
                    "status_code": status_code,
                },
            )

            span = trace.get_current_span()
            logger = logger_dep.from_request(request)

            if status_code >= 500:
                details = exception_fields(cause)
                span.add_event("exception", details)
                span.set_status(trace.StatusCode.ERROR)
                await logger.aerror("http request failed", status_code=status_code, **details)
            span.set_attributes(
                {
                    "error.type": type(cause).__name__,
                    http_attributes.HTTP_RESPONSE_STATUS_CODE: status_code,
                }
            )

            mini_app = is_mini_app_path(request.url.path)
            if mini_app and status_code == 500:
                response = JSONResponse(
                    {"detail": "Сервис не смог выполнить действие. Попробуй ещё раз через минуту."},
                    status_code=status_code,
                )
            elif self._debug:
                if (res := self._exception_mapper.apply_if_known(exc)) is not None:
                    response = res
                else:
                    response = JSONResponse(
                        {
                            "code": status_code,
                            "detail": "exception occurred",
                            "error": str(exc),
                            "error_type": type(exc).__name__,
                            "path": request.url.path,
                            "query_params": request.url.query,
                            "tracebacks": _get_tracebacks(exc),
                        },
                        status_code=status_code,
                    )
            else:
                response = self._exception_mapper.apply(exc)
            if mini_app:
                response.headers.update(PRIVATE)
            return response


class HandlerNotFoundError(Exception):
    """Carry a framework-generated 404 into the application error middleware.

    FastAPI's registered 404 handler chains the original exception as the cause.
    """


def _get_tracebacks(exc: Exception) -> list[list[str]]:
    """Collect traceback text for logging the exception and its causes."""
    tracebacks: list[list[str]] = []
    while exc is not None:
        tracebacks.append(
            list(itertools.chain.from_iterable(map(lambda x: x.split("\n"), traceback.format_tb(exc.__traceback__))))
        )
        tracebacks[-1].append(f"{exc.__class__.__module__}.{exc.__class__.__qualname__}: {exc}")
        exc = exc.__cause__
    return tracebacks
