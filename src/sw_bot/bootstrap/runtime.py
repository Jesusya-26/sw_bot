"""Explicit composition and ownership of process-scoped application resources."""

import logging
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from functools import cached_property
from typing import AsyncIterator

import structlog
from structlog.stdlib import BoundLogger

from sw_bot.application.ports.documents import DocumentStore
from sw_bot.application.ports.exports import ExportCache
from sw_bot.bootstrap.services import ApplicationServices, create_services
from sw_bot.bootstrap.storage import create_document_store, create_export_cache
from sw_bot.config import SWAPIConfig, SWBotConfig
from sw_bot.database.manager import PostgresConnectionManager
from sw_bot.observability.config import ObservabilityConfig
from sw_bot.observability.logging import configure_logging
from sw_bot.observability.otel_agent import OpenTelemetryAgent
from sw_bot.version import VERSION


@dataclass(frozen=True)
class Runtime:
    """Resources shared by use cases within one API or Telegram process."""

    connection_manager: PostgresConnectionManager
    logger: BoundLogger
    documents: DocumentStore
    export_cache: ExportCache | None = None

    @cached_property
    def services(self) -> ApplicationServices:
        """Compose the use cases once per process, reusing its database and storage resources."""
        return create_services(self.connection_manager, documents=self.documents, export_cache=self.export_cache)


def create_runtime(config: SWAPIConfig | SWBotConfig, *, service_name: str) -> Runtime:
    """Compose dependencies without opening database connections or listeners."""
    logger = structlog.get_logger(service_name)
    return Runtime(
        connection_manager=PostgresConnectionManager(
            master=config.db.master,
            replicas=config.db.replicas,
            logger=logger,
            application_name=f"{service_name}_{VERSION}",
        ),
        logger=logger,
        documents=create_document_store(config.storage),
        export_cache=create_export_cache(config.storage),
    )


@asynccontextmanager
async def runtime_lifespan(
    runtime: Runtime, observability: ObservabilityConfig, *, service_name: str
) -> AsyncIterator[Runtime]:
    """Close acquired resources on normal exit, cancellation and startup failure."""
    async with AsyncExitStack() as stack:
        stack.push_async_callback(runtime.connection_manager.shutdown)
        stack.push_async_callback(runtime.documents.aclose)
        if runtime.export_cache is not None:
            stack.push_async_callback(runtime.export_cache.aclose)
        root_logger = logging.getLogger()
        previous_handlers = set(root_logger.handlers)
        stack.callback(_close_logging_handlers, root_logger, previous_handlers)
        configure_logging(
            observability.logging,
            tracing_enabled=observability.jaeger is not None,
            service_name=service_name,
            service_version=VERSION,
        )
        telemetry = OpenTelemetryAgent(service_name, VERSION, observability.prometheus, observability.jaeger)
        stack.callback(telemetry.shutdown)
        await runtime.documents.initialize()
        if runtime.export_cache is not None:
            await runtime.export_cache.initialize()
        yield runtime


def _close_logging_handlers(root_logger: logging.Logger, previous_handlers: set[logging.Handler]) -> None:
    """Release handlers installed by this process runtime, preserving host handlers."""
    for handler in list(root_logger.handlers):
        if handler not in previous_handlers:
            root_logger.removeHandler(handler)
            handler.close()
