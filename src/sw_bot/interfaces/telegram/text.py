"""Deliver literal text and replace the current inline navigation screen."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import InlineKeyboardMarkup, Message, ReplyKeyboardMarkup

from sw_bot.interfaces.telegram.screens import current_screen, message_scope, send_rich_screen, without_media
from sw_bot.interfaces.telegram.style import formatted_parts
from sw_bot.messages import text as copy_text


@dataclass
class _CallbackOutput:
    """Track whether a callback edit or reply has produced a visible screen."""

    message: Message
    consumed: bool = False


_callback_output: ContextVar[_CallbackOutput | None] = ContextVar("callback_output", default=None)
_workspace_output = ContextVar("workspace_output", default=None)


@contextmanager
def workspace_output(render) -> Iterator[None]:
    """Reuse the same screens with an explicitly attached browser renderer."""
    token = _workspace_output.set(render)
    try:
        yield
    finally:
        _workspace_output.reset(token)


def in_workspace() -> bool:
    """Tell navigation whether it already runs in the browser."""
    return _workspace_output.get() is not None


@contextmanager
def editing_message(message: Message) -> Iterator[None]:
    """Allow one bounded inline screen to replace this callback's message."""
    token = _callback_output.set(_CallbackOutput(message))
    try:
        yield
    finally:
        _callback_output.reset(token)


@contextmanager
def new_messages() -> Iterator[None]:
    """Keep completed actions in chat history, even inside an inline callback."""
    token = _callback_output.set(None)
    try:
        with without_media():
            yield
    finally:
        _callback_output.reset(token)


async def send_text(
    message: Message,
    text: str,
    keyboard: InlineKeyboardMarkup | ReplyKeyboardMarkup | None = None,
    *,
    workspace_view=None,
) -> None:
    """Edit a single inline screen; send complete multi-part responses normally."""
    if (render := _workspace_output.get()) is not None:
        options = {"workspace_view": workspace_view} if workspace_view is not None else {}
        render(text, keyboard, current_screen(), **options)
        return
    content = text or copy_text("text.send_text.text_01")
    parts = formatted_parts(content, limit=4096 if getattr(content, "spoiler_spans", ()) else 3500)
    first_output = claim_inline_output(message)
    screen = current_screen()
    if screen is not None and (screen.images or message_scope(message) == screen.scope):
        await send_rich_screen(message, screen, parts, keyboard, editing=first_output)
        return
    media_message = (
        bool(getattr(message, "photo", None))
        or bool(getattr(message, "rich_message", None))
        or getattr(message, "content_type", "text") != "text"
    )
    editable_keyboard = keyboard is None or isinstance(keyboard, InlineKeyboardMarkup)
    can_edit = not media_message and editable_keyboard and callable(getattr(message, "edit_text", None))
    if first_output and len(parts) == 1 and can_edit:
        part = parts[0]
        content = part.pop("text")
        try:
            await message.edit_text(content, **part, reply_markup=keyboard)
        except TelegramBadRequest as exc:
            if "message is not modified" not in exc.message.casefold():
                raise
        return
    for index, part in enumerate(parts):
        content = part.pop("text")
        await message.answer(content, **part, reply_markup=keyboard if index == len(parts) - 1 else None)
    if first_output and media_message and callable(getattr(message, "edit_reply_markup", None)):
        try:
            await message.edit_reply_markup(reply_markup=None)
        except TelegramBadRequest as exc:
            if "message is not modified" not in exc.message.casefold():
                raise


def claim_inline_output(message: Message) -> bool:
    """Reserve this callback's one editable screen for text or media delivery."""
    output = _callback_output.get()
    first_output = output is not None and output.message is message and not output.consumed
    if first_output:
        output.consumed = True
    return first_output
