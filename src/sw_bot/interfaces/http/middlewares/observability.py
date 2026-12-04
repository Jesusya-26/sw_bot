"""Propagate trace context and record safe request-level telemetry."""

import asyncio
import time
import uuid

from fastapi import FastAPI, Request
from opentelemetry import trace
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from starlette.middleware.base import BaseHTTPMiddleware
from structlog.contextvars import bound_contextvars

from sw_bot.interfaces.http.dependencies import logger_dep
from sw_bot.interfaces.http.observability.metrics import Metrics
from sw_bot.interfaces.http.observability.utils import URLsMapper, request_method
from sw_bot.observability.utils import get_tracing_headers

_tracer = trace.get_tracer(__name__)
_trace_context = TraceContextTextMapPropagator()


class ObservabilityMiddleware(BaseHTTPMiddleware):  # pylint: disable=too-few-public-methods
    """Measure handler latency and correlate responses, logs, metrics and server spans.

    Record route templates only. Unknown URLs and methods share fixed buckets.
    Raw paths, query strings, headers and client identifiers are never attached.
    """

    def __init__(self, app: FastAPI, metrics: Metrics, urls_mapper: URLsMapper):
        """Bind the HTTP instruments and fixed-label route mapper."""
        super().__init__(app)
        self._http_metrics = metrics.http
        self._urls_mapper = urls_mapper

    async def dispatch(self, request: Request, call_next):
        """Track an HTTP request through completion, cancellation or unexpected failure."""
        method = request_method(request)
        route = self._urls_mapper.map(method, request.url.path)
        request_id = str(uuid.uuid4())
        logger = logger_dep.from_request(request).bind(request_id=request_id, method=method, route=route)
        logger_dep.attach_to_request(request, logger)
        parent = _trace_context.extract(request.headers)
        with (
            bound_contextvars(request_id=request_id, method=method, route=route),
            _tracer.start_as_current_span(
                f"{method} {route}",
                context=parent,
                kind=trace.SpanKind.SERVER,
                attributes={"http.request.method": method, "http.route": route, "request.id": request_id},
                record_exception=False,
                set_status_on_exception=False,
            ) as span,
        ):
            start = time.monotonic()
            status_code = 500
            self._http_metrics.inflight_requests.add(1)
            try:
                response = await call_next(request)
                status_code = response.status_code
                response.headers.update({"X-Request-Id": request_id, **get_tracing_headers()})
            except asyncio.CancelledError:
                status_code = 499
                raise
            finally:
                duration = time.monotonic() - start
                self._http_metrics.inflight_requests.add(-1)
                attributes = {"method": method, "route": route, "status_code": status_code}
                self._http_metrics.requests_finished.add(1, attributes)
                self._http_metrics.request_processing_duration.record(duration, attributes)
                span.set_attribute("http.response.status_code", status_code)
                if status_code >= 500:
                    span.set_status(trace.StatusCode.ERROR)
                log = logger.adebug if route.startswith("/health_check/") and status_code < 400 else logger.ainfo
                await log("http request completed", status_code=status_code, duration_seconds=round(duration, 4))
        return response
