"""Confirm SWAY requests only after an explicit action in the private bot chat."""

import os
import re

import aiohttp
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from sw_bot.application.errors import BlockedActorError, UnknownActorError

PAYLOAD = re.compile(r"sway_([ai]_[a-zA-Z0-9_-]{24})")


async def allowed(services, telegram_id):
    """Check SWAY access before showing a deep link or exchanging a code."""
    try:
        return await services.shinobipass.content.feature_available(telegram_id=telegram_id, feature_key="sway")
    except (UnknownActorError, BlockedActorError):
        return False


async def show_request(message: Message, argument: str, services) -> None:
    """Distinguish a device approval from a room invitation."""
    if not os.environ.get("SWAY_INTERNAL_URL") or not PAYLOAD.fullmatch(argument):
        await message.answer("Ссылка SWAY недоступна.")
        return
    if not await allowed(services, message.chat.id):
        await message.answer("Для вашего аккаунта доступ к SWAY пока закрыт.")
        return
    if argument.startswith("sway_a_"):
        title = (
            f"Вход в SWAY REMASTERED • {argument[-6:]}\n"
            "Сверьте код на своём ПК. Если вход запрашивали не вы, отклоните его."
        )
        label = "Подтвердить вход"
    else:
        title = "Вас приглашают в комнату SWAY REMASTERED. После принятия откройте сетевую игру на ПК."
        label = "Принять приглашение"
    keys = [
        [InlineKeyboardButton(text=label, callback_data=argument)],
        [InlineKeyboardButton(text="Отклонить", callback_data="sway_cancel")],
    ]
    await message.answer(title, reply_markup=InlineKeyboardMarkup(inline_keyboard=keys))


async def confirm(callback: CallbackQuery, services) -> None:
    """Use only the account of the verified sender, never an id from callback data."""
    message = callback.message
    if not isinstance(message, Message) or message.chat.type != "private" or message.chat.id != callback.from_user.id:
        await callback.answer()
        return
    await callback.answer()
    if callback.data == "sway_cancel":
        await message.edit_text("Запрос отклонён.")
        return
    match = PAYLOAD.fullmatch(callback.data or "")
    endpoint = os.environ.get("SWAY_INTERNAL_URL", "").rstrip("/")
    secret = os.environ.get("SWAY_BOT_SECRET", "")
    if not match or not endpoint or not secret:
        await message.edit_text("Запрос SWAY недоступен.")
        return
    try:
        actor = await services.identity.get_actor(telegram_id=callback.from_user.id)
    except (UnknownActorError, BlockedActorError):
        await message.edit_text("Для игры нужен действующий аккаунт ШBot. Откройте /start.")
        return
    if not await allowed(services, callback.from_user.id):
        await message.edit_text("Для вашего аккаунта доступ к SWAY пока закрыт.")
        return
    await _exchange(message, endpoint, secret, match[1], actor.user_id)


async def _exchange(message, endpoint, secret, payload, user_id):
    """Submit only the verified account for a short-lived request."""
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6)) as client:
            async with client.post(
                endpoint + "/internal/confirm",
                json={"payload": payload, "user_id": user_id},
                headers={"X-Sway-Key": secret},
                allow_redirects=False,
            ) as response:
                if response.status == 410:
                    await message.edit_text("Ссылка устарела или уже использована.")
                    return
                if response.status != 200:
                    await message.answer("Сервер SWAY недоступен. Повторите позже.")
                    return
    except (aiohttp.ClientError, TimeoutError):
        await message.answer("Пока нет связи со SWAY. Повторите позже.")
        return
    result = "Вход подтверждён." if payload.startswith("a_") else "Приглашение принято."
    await message.edit_text(result + " Вернитесь в SWAY REMASTERED на ПК.")
