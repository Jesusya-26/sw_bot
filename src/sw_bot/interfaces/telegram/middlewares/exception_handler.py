"""Telegram bot exception handling middleware."""

from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject, Update
from opentelemetry import trace
from structlog.stdlib import BoundLogger

from sw_bot.application import errors
from sw_bot.application.ports.documents import DocumentStorageError
from sw_bot.interfaces.telegram.style import card, split_text, utf16_length
from sw_bot.interfaces.telegram.text import new_messages, send_text
from sw_bot.messages import text as copy_text
from sw_bot.observability.utils import exception_fields
from sw_bot.shared.errors.common import AccessDeniedError, EntityNotFoundById


def _business_error_message(exc: Exception) -> str | None:
    """Choose the public text exposed by a known business failure."""
    messages = {
        errors.ApplicationValidationError: None,
        errors.UnknownActorError: copy_text("exception_handler._business_error_message.text_01"),
        errors.BlockedActorError: copy_text("exception_handler._business_error_message.text_02"),
        errors.CharacterUnavailableError: copy_text("exception_handler._business_error_message.text_03"),
        EntityNotFoundById: copy_text("exception_handler._business_error_message.text_04"),
        AccessDeniedError: copy_text("exception_handler._business_error_message.text_05"),
    }
    if isinstance(exc, (errors.ApplicationValidationError, DocumentStorageError)):
        return exc.public_message
    return next((text for error_type, text in messages.items() if isinstance(exc, error_type)), None)


class ExceptionHandlerMiddleware(BaseMiddleware):  # pylint: disable=too-few-public-methods
    """Present expected failures safely and log unexpected handler errors."""

    def __init__(self, logger: BoundLogger) -> None:
        """Bind the logger used when a Telegram handler fails."""
        self._logger = logger

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        """Translate handler errors into user-facing Telegram feedback."""
        try:
            return await handler(event, data)
        except Exception as exc:  # pylint: disable=broad-except
            logger: BoundLogger = data.get("logger", self._logger)
            data["exception_handled"] = True
            text = _business_error_message(exc)
            if text is not None:
                await logger.awarning("telegram operation rejected", error_type=type(exc).__name__)
            else:
                details = exception_fields(exc)
                trace.get_current_span().add_event("exception", details)
                await logger.aerror("failed to handle telegram update", **details)
            await _notify_about_error(
                event, text or copy_text("exception_handler.ExceptionHandlerMiddleware.__call__.text_01")
            )
            return None


async def _notify_about_error(event: TelegramObject, text: str) -> None:
    """Deliver errors in callback alerts or separate, persistent chat messages.

    Alerts have a short text limit. When the callback belongs to the caller's
    private chat, longer instructions go into a new message below the current card.
    """
    title = copy_text("exception_handler._notify_about_error.text_01")
    callback_query = _extract_callback_query(event)
    if callback_query is not None:
        if utf16_length(text) <= 200:
            await callback_query.answer(text, show_alert=True)
            return
        message = callback_query.message
        if (
            not isinstance(message, Message)
            or message.chat.type != "private"
            or message.chat.id != callback_query.from_user.id
        ):
            await callback_query.answer(split_text(text, 199)[0].rstrip() + "…", show_alert=True)
            return
        await callback_query.answer(copy_text("exception_handler.details_in_chat"))
    else:
        message = _extract_message(event)
    if message is not None:
        with new_messages():
            await send_text(message, card(title, text, icon=copy_text("icons.warning")))


def _extract_message(event: TelegramObject) -> Message | None:
    """Find a replyable message inside the incoming Telegram event."""
    if isinstance(event, Message):
        return event
    if isinstance(event, Update):
        return event.message
    return getattr(event, "message", None)


def _extract_callback_query(event: TelegramObject) -> CallbackQuery | None:
    """Find the callback query used to acknowledge an interaction."""
    if isinstance(event, CallbackQuery):
        return event
    if isinstance(event, Update):
        return event.callback_query
    return getattr(event, "callback_query", None)
