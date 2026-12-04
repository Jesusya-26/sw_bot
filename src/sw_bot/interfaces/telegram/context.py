"""Dependencies available to Telegram handlers."""

from dataclasses import dataclass

from structlog.stdlib import BoundLogger

from sw_bot.bootstrap.runtime import Runtime
from sw_bot.config import SWBotConfig
from sw_bot.database.manager import PostgresConnectionManager
from sw_bot.interfaces.telegram.observability.metrics import Metrics


@dataclass(frozen=True)
class BotContext:
    """Hold the shared process context exposed to Telegram handlers."""

    config: SWBotConfig
    runtime: Runtime
    metrics: Metrics

    @property
    def logger(self) -> BoundLogger:
        """Return the logger initialized for the bot process."""
        return self.runtime.logger

    @property
    def connection_manager(self) -> PostgresConnectionManager:
        """Return the database connection manager owned by the bot process."""
        return self.runtime.connection_manager
