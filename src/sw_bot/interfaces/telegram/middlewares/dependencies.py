"""Middleware that injects shared dependencies into aiogram handler data."""

from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject

from sw_bot.interfaces.telegram.context import BotContext


class DependencyMiddleware(BaseMiddleware):  # pylint: disable=too-few-public-methods
    """Expose shared app objects through aiogram dependency injection."""

    def __init__(self, context: BotContext) -> None:
        """Store process dependencies for injection into bot handlers."""
        self._context = context

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        """Add the shared context and services to the handler invocation."""
        data["bot_context"] = self._context
        data["config"] = self._context.config
        data["connection_manager"] = self._context.connection_manager
        data["services"] = self._context.runtime.services
        data["metrics"] = self._context.metrics
        data.setdefault("logger", self._context.logger)
        return await handler(event, data)
