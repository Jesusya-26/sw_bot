"""Private-chat adapters for the caller's active character."""

from aiogram import Router
from aiogram.filters import Command, CommandObject
from aiogram.types import Message

from sw_bot.bootstrap.services import ApplicationServices
from sw_bot.interfaces.telegram.presentation import VALUE_LABELS
from sw_bot.interfaces.telegram.style import card
from sw_bot.interfaces.telegram.text import send_text
from sw_bot.messages import text as copy_text
from sw_bot.modules.characters.contracts import CharacterSummary


async def _trusted_sender(message: Message) -> int | None:
    """Read the actor ID from the Telegram sender supplied by the dispatcher."""
    if message.chat.type != "private":
        await send_text(
            message,
            card(
                copy_text("application.show_start.text_01"),
                copy_text("characters._trusted_sender.text_02"),
                icon=copy_text("icons.locked"),
            ),
        )
        return None
    if message.from_user is None:
        return None
    return message.from_user.id


def _format_summary(character: CharacterSummary) -> str:
    """Format the summary of the character selected by a command."""
    return card(
        character.name,
        copy_text(
            "characters._format_summary.text_01",
            character_id=character.character_id,
            value=VALUE_LABELS.get(character.status, character.status),
            value_2=character.village_id if character.village_id is not None else "—",
            value_3=character.rank_id if character.rank_id is not None else "—",
            value_4=character.clan_id if character.clan_id is not None else "—",
        ),
        icon=copy_text("icons.character"),
    )


async def me(message: Message, services: ApplicationServices) -> None:
    """Show the caller's currently selected character."""
    telegram_id = await _trusted_sender(message)
    if telegram_id is None:
        return
    character = await services.characters.get_active(telegram_id=telegram_id)
    if character is None:
        await send_text(
            message,
            card(
                copy_text("characters.me.text_01"),
                copy_text("characters.me.text_02"),
                icon=copy_text("icons.character"),
            ),
        )
        return
    await send_text(message, _format_summary(character))


async def select_character(message: Message, command: CommandObject, services: ApplicationServices) -> None:
    """Select a character owned by the caller using the command arguments."""
    telegram_id = await _trusted_sender(message)
    if telegram_id is None:
        return
    argument = (command.args or "").strip()
    if not argument.isascii() or not argument.isdecimal() or len(argument) > 19:
        await send_text(
            message,
            card(copy_text("characters.select_character.text_01"), copy_text("characters.select_character.text_02")),
        )
        return
    character_id = int(argument)
    if not 0 < character_id <= 2**63 - 1:
        await send_text(
            message,
            card(copy_text("characters.select_character.text_01"), copy_text("characters.select_character.text_02")),
        )
        return
    character = await services.characters.select_active(telegram_id=telegram_id, character_id=character_id)
    await send_text(
        message,
        card(
            copy_text("characters.select_character.text_05"),
            _format_summary(character),
            icon=copy_text("icons.success"),
        ),
    )


def create_router() -> Router:
    """Register character commands with their access checks."""
    router = Router(name="characters")
    router.message.register(me, Command("me"))
    router.message.register(select_character, Command("character"))
    return router
