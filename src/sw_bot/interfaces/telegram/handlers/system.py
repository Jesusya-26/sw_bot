"""System Telegram bot handlers."""

from aiogram import F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import Message

from sw_bot.bootstrap.services import ApplicationServices
from sw_bot.database.manager import PostgresConnectionManager
from sw_bot.interfaces.telegram.style import card
from sw_bot.interfaces.telegram.text import send_text
from sw_bot.messages import text as copy_text
from sw_bot.modules.system import service as system_logic

from . import sway
from .application import show_start
from .world_map import show_world_map


async def start(message: Message, services, command: CommandObject) -> None:
    """Open the atlas from its deep link or continue the normal bot onboarding."""
    if message.chat.type == "private" and (command.args or "").startswith("sway_"):
        await sway.show_request(message, command.args or "", services)
        return
    if command.args == "map" and message.chat.type == "private":
        await show_world_map(message)
        return
    await show_start(message, services)


async def _authorize_diagnostics(message: Message, services: ApplicationServices) -> bool:
    """Check the trusted private-chat sender against current database privileges."""
    if message.chat.type != "private" or message.from_user is None:
        await send_text(
            message,
            card(
                copy_text("application.show_start.text_01"),
                copy_text("application.on_callback.text_02"),
                icon=copy_text("icons.comment"),
            ),
        )
        return False
    actor = await services.identity.get_actor(telegram_id=message.from_user.id)
    if not actor.is_superadmin:
        await send_text(
            message,
            card(
                copy_text("system._authorize_diagnostics.text_03"),
                copy_text("system._authorize_diagnostics.text_04"),
                icon=copy_text("icons.locked"),
            ),
        )
        return False
    return True


async def ping(message: Message, services: ApplicationServices) -> None:
    """Handle /ping only for an unblocked superadministrator in a private chat."""
    if not await _authorize_diagnostics(message, services):
        return
    await send_text(
        message,
        card(copy_text("system.ping.text_01"), copy_text("system.ping.text_02"), icon=copy_text("icons.success")),
    )


async def ping_db(
    message: Message, connection_manager: PostgresConnectionManager, services: ApplicationServices
) -> None:
    """Check database connectivity after authorizing the current superadministrator."""
    if not await _authorize_diagnostics(message, services):
        return
    readonly = "readonly" in (message.text or "").lower()
    if await system_logic.ping_db(connection_manager, readonly):
        await send_text(
            message,
            card(
                copy_text("system.ping_db.text_01"),
                copy_text("system.ping_db.text_02"),
                icon=copy_text("icons.success"),
            ),
        )
        return
    await send_text(
        message,
        card(copy_text("system.ping_db.text_01"), copy_text("system.ping_db.text_04"), icon=copy_text("icons.warning")),
    )


def create_router() -> Router:
    """Each dispatcher owns fresh routers; aiogram routers cannot be shared."""
    router = Router(name="system")
    router.message.register(start, CommandStart())
    router.callback_query.register(sway.confirm, F.data.startswith("sway_"))
    router.message.register(ping, Command("ping"))
    router.message.register(ping_db, Command("ping_db"))
    return router
