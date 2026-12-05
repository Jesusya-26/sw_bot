"""Telegram bot and dispatcher initialization."""

from aiogram import Bot, Dispatcher, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.fsm.storage.memory import SimpleEventIsolation

from sw_bot.config import SWBotConfig
from sw_bot.interfaces.telegram.context import BotContext
from sw_bot.interfaces.telegram.handlers import get_routers
from sw_bot.interfaces.telegram.middlewares.dependencies import DependencyMiddleware
from sw_bot.interfaces.telegram.middlewares.exception_handler import ExceptionHandlerMiddleware
from sw_bot.interfaces.telegram.middlewares.observability import ObservabilityMiddleware


def create_bot(config: SWBotConfig) -> Bot:
    """Create Telegram bot client."""
    return Bot(
        token=config.bot.token.get_secret_value(),
        default=DefaultBotProperties(parse_mode=config.bot.default_parse_mode),
    )


def create_dispatcher(context: BotContext) -> Dispatcher:
    """Create dispatcher with middlewares and routers."""
    # A later message must read the form revision committed by the preceding update.
    dispatcher = Dispatcher(events_isolation=SimpleEventIsolation())

    _setup_middlewares(dispatcher, context)
    _include_routers(dispatcher, get_routers())

    return dispatcher


def _setup_middlewares(dispatcher: Dispatcher, context: BotContext) -> None:
    """Install Telegram middleware in the order handlers expect."""
    dispatcher.update.outer_middleware(ObservabilityMiddleware(context.logger, context.metrics))
    dispatcher.update.outer_middleware(ExceptionHandlerMiddleware(context.logger))
    dispatcher.update.outer_middleware(DependencyMiddleware(context))


def _include_routers(dispatcher: Dispatcher, routers: list[Router]) -> None:
    """Register the bot command and application routers with the dispatcher."""
    for router in routers:
        dispatcher.include_router(router)
