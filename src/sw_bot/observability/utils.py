"""Build correlation metadata without exposing request data in telemetry."""

from pathlib import Path
from traceback import extract_tb

from opentelemetry import trace


def get_tracing_headers() -> dict[str, str]:
    """Extract tracing headers from the current OpenTelemetry span context.

    Returns:
        A dictionary containing span and trace identifiers if tracing is active,
        otherwise an empty dictionary.
    """
    ctx = trace.get_current_span().get_span_context()
    if not ctx.is_valid or ctx.is_remote:
        return {}
    return {
        "X-Span-Id": format(ctx.span_id, "016x"),
        "X-Trace-Id": format(ctx.trace_id, "032x"),
    }


def exception_fields(error: BaseException) -> dict[str, str]:
    """Keep the class and frame locations without rendering exception messages or source lines.

    HTTP errors, SQL messages and Telegram library exceptions can embed
    credentials, request data, or response bodies. Use these fields on
    transport boundaries in place of serializing the exception itself.
    """
    return {
        "exception.type": f"{type(error).__module__}.{type(error).__qualname__}",
        "exception.stacktrace": "\n".join(
            f"{Path(frame.filename).name}:{frame.lineno} in {frame.name}" for frame in extract_tb(error.__traceback__)
        ),
    }
