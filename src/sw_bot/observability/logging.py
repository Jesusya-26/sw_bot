"""Observability helper functions are defined here."""

import json
import logging
import re
import sys
from logging.handlers import WatchedFileHandler
from pathlib import Path
from typing import Any

import structlog
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.grpc._log_exporter import OTLPLogExporter
from opentelemetry.sdk._logs import (
    LoggerProvider,
    LoggingHandler,
    LogRecordProcessor,
    ReadWriteLogRecord,
)
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
from opentelemetry.util.types import Attributes

from sw_bot import __version__

from .config import ExporterConfig, FileLogger, LoggingConfig, LoggingLevel, StderrFormat
from .otel_agent import get_resource


def configure_logging(
    config: LoggingConfig,
    tracing_enabled: bool,
    service_name: str = "SWBot",
    service_version: str = __version__,
) -> structlog.stdlib.BoundLogger:
    """Install structured logging processors and the enabled sinks on the process root logger."""
    common = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        _service_field(service_name),
    ]
    if tracing_enabled:
        common.append(_add_open_telemetry_spans)
    processors = [
        structlog.stdlib.filter_by_level,
        *common,
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        _redact_telegram_credentials,
        structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
    ]

    structlog.configure(
        processors=processors,
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    root_logger = logging.getLogger()
    root_logger.setLevel(config.root_logger_level)

    foreign = [*common, structlog.processors.format_exc_info, _redact_telegram_credentials]
    if config.stderr_level is not None:
        _configure_stderr_logger(root_logger, config.stderr_level, config.stderr_format, foreign)

    if config.files:
        _configure_file_loggers(root_logger, config.files, foreign)

    if config.exporter is not None:
        _configure_otel_exporter(root_logger, config.exporter, service_name, service_version)

    return structlog.get_logger(service_name)


_level_name_mapping: dict[LoggingLevel, int] = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
    "CRITICAL": logging.CRITICAL,
}


def _formatter(renderer, foreign) -> structlog.stdlib.ProcessorFormatter:
    """Apply the same fields to Python logging and remove formatter internals."""
    return structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=foreign,
        processors=[structlog.stdlib.ProcessorFormatter.remove_processors_meta, renderer],
    )


def _json_renderer():
    """Serialize Unicode messages legibly in single-line JSON."""
    return structlog.processors.JSONRenderer(ensure_ascii=False)


def _configure_stderr_logger(
    root_logger: logging.Logger, level: LoggingLevel, output_format: StderrFormat, foreign
) -> None:
    """Attach the configured JSON or readable local console sink."""
    stderr_handler = logging.StreamHandler(sys.stderr)
    renderer = (
        _json_renderer() if output_format == "json" else structlog.dev.ConsoleRenderer(colors=sys.stderr.isatty())
    )
    stderr_handler.setFormatter(_formatter(renderer, foreign))
    stderr_handler.setLevel(_level_name_mapping[level])
    root_logger.addHandler(stderr_handler)


def _configure_file_loggers(root_logger: logging.Logger, config_files: list[FileLogger], foreign) -> None:
    """Write JSON and reopen renamed log files on the next record after logrotate."""
    files = {logger_config.filename: logger_config.level for logger_config in config_files}
    for filename, level in files.items():
        Path(filename).parent.mkdir(parents=True, exist_ok=True)
        file_handler = WatchedFileHandler(filename=filename, encoding="utf-8")
        file_handler.setFormatter(_formatter(_json_renderer(), foreign))
        file_handler.setLevel(_level_name_mapping[level])
        root_logger.addHandler(file_handler)


def _configure_otel_exporter(
    root_logger: logging.Logger,
    config: ExporterConfig,
    service_name: str,
    service_version: str,
) -> None:
    """Attach the batched OTLP log exporter and its record-preparation processor."""
    logger_provider = LoggerProvider(
        resource=get_resource(service_name=service_name, service_version=service_version), shutdown_on_exit=False
    )

    otlp_exporter = OTLPLogExporter(endpoint=config.endpoint, insecure=config.tls_insecure)
    logger_provider.add_log_record_processor(OtelLogPreparationProcessor())
    logger_provider.add_log_record_processor(BatchLogRecordProcessor(otlp_exporter))

    exporter_handler = AttrFilteredLoggingHandler(
        level=config.level,
        logger_provider=logger_provider,
    )
    exporter_handler.setLevel(_level_name_mapping[config.level])
    root_logger.addHandler(exporter_handler)


def _add_open_telemetry_spans(_, __, event_dict: dict):
    """Correlate logs for sampled and unsampled local spans."""
    ctx = trace.get_current_span().get_span_context()
    if not ctx.is_valid or ctx.is_remote:
        return event_dict

    event_dict["span_id"] = format(ctx.span_id, "016x")
    event_dict["trace_id"] = format(ctx.trace_id, "032x")

    return event_dict


def _service_field(service_name: str):
    """Build the processor that names the application emitting a record."""

    def enrich(_, __, event_dict: dict) -> dict:
        """Attach the same service name to every local sink."""
        event_dict["service"] = service_name
        return event_dict

    return enrich


_TELEGRAM_TOKEN = re.compile(r"(?<!\d)\d{5,}:[A-Za-z0-9_-]{20,}")


def _redact_telegram_credentials(_, __, event_dict: dict) -> dict:
    """Mask Telegram bot tokens that vendor exceptions sometimes put in URLs."""
    return {
        name: _TELEGRAM_TOKEN.sub("[REDACTED]", value) if isinstance(value, str) else value
        for name, value in event_dict.items()
    }


class AttrFilteredLoggingHandler(LoggingHandler):
    """Send structured Python records to OpenTelemetry without internal logging attributes."""

    DROP_ATTRIBUTES = ["_logger"]

    def __init__(self, *, level: int | str, logger_provider: LoggerProvider) -> None:
        """Bind the logging handler to the provider it will close with the runtime."""
        super().__init__(level=level, logger_provider=logger_provider)
        self.owned_provider: LoggerProvider | None = logger_provider

    def close(self) -> None:
        """The exporter provider is owned by the runtime-installed handler."""
        provider = getattr(self, "owned_provider", None)
        if provider is not None:
            self.owned_provider = None
            provider.shutdown()
        super().close()

    @staticmethod
    def _get_attributes(record: logging.LogRecord) -> Attributes:
        """Remove internal fields before the provider receives the exported attributes."""
        attributes = LoggingHandler._get_attributes(record)
        for attr in AttrFilteredLoggingHandler.DROP_ATTRIBUTES:
            if attr in attributes:
                del attributes[attr]
        return _redact_telegram_credentials(None, None, attributes)


class OtelLogPreparationProcessor(LogRecordProcessor):
    """Processor which moves everything except message from log record body to attributes."""

    def on_emit(self, log_record: ReadWriteLogRecord) -> None:
        """Move structured body fields into attributes and retain the event as the log message."""
        body = log_record.log_record.body
        if isinstance(body, str):
            log_record.log_record.body = self._format_value(body)
            return
        if not isinstance(body, dict) or "event" not in body:
            return
        for key in body:
            if key == "event":
                continue
            save_key = key
            if key in log_record.log_record.attributes:
                save_key = f"{key}__body"
            log_record.log_record.attributes[save_key] = self._format_value(body[key])
        log_record.log_record.body = self._format_value(body["event"])

    def _format_value(self, value: Any) -> str:
        """Convert structured fields to JSON and scalar values to strings for export."""
        if isinstance(value, (dict, list)):
            return _TELEGRAM_TOKEN.sub("[REDACTED]", json.dumps(value, ensure_ascii=False, default=str))
        return _TELEGRAM_TOKEN.sub("[REDACTED]", str(value))

    def force_flush(self, timeout_millis=30000):
        """Implement the processor flush hook; this stateless processor has no pending records."""
        return True

    def shutdown(self):
        """Implement the lifecycle hook for a processor that owns no resources."""
