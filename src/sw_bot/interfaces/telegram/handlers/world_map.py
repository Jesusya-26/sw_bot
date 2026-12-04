"""Launch the read-only world atlas from a private Telegram conversation."""

from aiogram.types import InlineKeyboardButton, Message, WebAppInfo

from sw_bot.interfaces.telegram.controls import send
from sw_bot.interfaces.telegram.style import card
from sw_bot.messages import text as copy_text
from sw_bot.modules.world_map.config import world_map_enabled

from .shinobipass_common import configured_app_url


async def show_world_map(message: Message) -> None:
    """Send the public Mini App launch button without touching a draft."""
    if message.from_user is None:
        return
    title = copy_text("world_map.menu")
    url = configured_app_url("/app/map") if world_map_enabled() else None
    if url is None:
        await send(message, card(title, copy_text("world_map.unavailable")))
        return
    await send(
        message,
        card(title, copy_text("world_map.launch_hint")),
        [[InlineKeyboardButton(text=copy_text("world_map.open"), web_app=WebAppInfo(url=url))]],
    )
