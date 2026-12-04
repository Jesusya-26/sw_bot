"""Deliver a Mini App export to the verified account's private Telegram chat."""

# Keep document downloads available without loading the optional Telegram client.
# pylint: disable=import-outside-toplevel

import os

from fastapi import HTTPException

from sw_bot.interfaces.http.web_http import PRIVATE


async def deliver_dossier_document(telegram_id: int, content: bytes, file_name: str) -> None:
    """Send the file to the authenticated user and explain how to open the bot if delivery fails."""
    from aiogram import Bot
    from aiogram.exceptions import TelegramAPIError
    from aiogram.types import BufferedInputFile

    try:
        async with Bot(os.environ["TELEGRAM_BOT_TOKEN"]) as bot:
            await bot.send_document(chat_id=telegram_id, document=BufferedInputFile(content, file_name))
    except TelegramAPIError:
        raise HTTPException(
            502, "Не удалось отправить файл. Открой личный чат с ботом и попробуй ещё раз.", headers=PRIVATE
        ) from None
