"""Render entity media and readable text as one persistent Telegram rich card."""

from base64 import b64decode, urlsafe_b64encode
from binascii import Error as Base64Error
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from re import fullmatch

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import BufferedInputFile, InputMediaPhoto, InputRichMessage
from aiogram.utils.text_decorations import html_decoration


@dataclass(frozen=True)
class MediaScreen:
    """Associate already authorized previews with one character or building."""

    kind: str
    target_id: int
    images: tuple[BufferedInputFile, ...]
    view_callback: str | None = None
    return_callback: str | None = None

    @property
    def scope(self) -> str:
        """Return the nonvisual anchor used to recognize the card after restart."""
        return f"sw-card-{self.kind}-{self.target_id}"


_screen: ContextVar[MediaScreen | None] = ContextVar("media_screen", default=None)


@contextmanager
def media_screen(
    kind: str,
    target_id: int,
    images: Sequence[BufferedInputFile],
    *,
    view_action: str | None = None,
    return_action: str | None = None,
) -> Iterator[None]:
    """Retain entity images for every navigation screen inside this context."""
    if kind not in {"character", "building", "mission"} or not isinstance(target_id, int) or target_id <= 0:
        raise ValueError("invalid media screen target")
    token = _screen.set(MediaScreen(kind, target_id, tuple(images), view_action, return_action))
    try:
        yield
    finally:
        _screen.reset(token)


@contextmanager
def without_media() -> Iterator[None]:
    """Keep action receipts independent of the surrounding entity card."""
    token = _screen.set(None)
    try:
        yield
    finally:
        _screen.reset(token)


def current_screen() -> MediaScreen | None:
    """Return the media selected for the current handler output."""
    return _screen.get()


def _anchor_names(message) -> Iterator[str]:
    """Accept both block anchors and Telegram's normalized paragraph anchors."""
    blocks = getattr(getattr(message, "rich_message", None), "blocks", ())
    if not isinstance(blocks, (list, tuple)):
        return
    for block in blocks:
        text = block.get("text") if isinstance(block, dict) else getattr(block, "text", None)
        values = (block, *text) if isinstance(text, (list, tuple)) else (block,)
        for value in values:
            kind = value.get("type") if isinstance(value, dict) else getattr(value, "type", None)
            name = value.get("name") if isinstance(value, dict) else getattr(value, "name", None)
            if kind == "anchor" and isinstance(name, str):
                yield name


def message_scope(message) -> str | None:
    """Read only a recognized entity anchor, never infer authority from the message."""
    for name in _anchor_names(message):
        if fullmatch(r"sw-card-(character|building|mission)-[1-9][0-9]*", name):
            return name
    return None


def _navigation_anchor(callback: str | None, label: str) -> str:
    """Resolve the current screen anchor from its callback action."""
    if callback is None:
        return ""
    if not callback.startswith("sw:") or not callback.isascii() or len(callback) > 64:
        raise ValueError("invalid screen navigation callback")
    encoded = urlsafe_b64encode(callback.encode("ascii")).decode("ascii").rstrip("=")
    return f'<a name="sw-{label}-{encoded}"></a>'


def _navigation_callback(message, label: str) -> str | None:
    """Read the callback used to navigate back from the current screen."""
    prefix = f"sw-{label}-"
    for name in _anchor_names(message):
        if not name.startswith(prefix):
            continue
        encoded = name.removeprefix(prefix)
        if not encoded or len(encoded) > 88:
            continue
        try:
            callback = b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True).decode("ascii")
        except (Base64Error, UnicodeError, ValueError):
            continue
        if callback.startswith("sw:") and len(callback) <= 64:
            return callback
    return None


def view_callback(message) -> str | None:
    """Recover a card's canonical location; callers still authorize its target."""
    return _navigation_callback(message, "view")


def return_callback(message) -> str | None:
    """Recover the gallery origin without relying on process-local navigation state."""
    return _navigation_callback(message, "return")


def _rich_content(screen: MediaScreen, parts: Sequence[dict]) -> InputRichMessage:
    """Preserve literal text, native emphasis, and private multipart image uploads."""
    text = "".join(html_decoration.unparse(part["text"], part.get("entities") or []) for part in parts)
    photos = "".join(f'<img src="tg://photo?id=image_{index}"/>' for index in range(len(screen.images)))
    if len(screen.images) > 1:
        photos = f"<tg-collage>{photos}</tg-collage>"
    # Source descriptions may contain block quotations, which cannot be nested in a paragraph.
    anchors = _navigation_anchor(screen.view_callback, "view") + _navigation_anchor(screen.return_callback, "return")
    html = f'<a name="{screen.scope}"></a>{anchors}{photos}{text.replace(chr(10), "<br/>")}'
    # aiogram 3.29 accepts new Bot API fields as extras and serializes their files natively.
    return InputRichMessage(
        html=html,
        media=[
            {"id": f"image_{index}", "media": InputMediaPhoto(media=photo)} for index, photo in enumerate(screen.images)
        ],
    )


async def send_rich_screen(message, screen: MediaScreen, parts: Sequence[dict], keyboard, *, editing: bool) -> None:
    """Edit within one entity; open another entity as a fresh navigation message."""
    content = _rich_content(screen, parts)
    if editing and message_scope(message) == screen.scope:
        try:
            await message.edit_text(rich_message=content, parse_mode=None, reply_markup=keyboard)
        except TelegramBadRequest as exc:
            if "message is not modified" not in exc.message.casefold():
                raise
        return
    await message.bot.send_rich_message(chat_id=message.chat.id, rich_message=content, reply_markup=keyboard)
    if editing and callable(getattr(message, "edit_reply_markup", None)):
        try:
            await message.edit_reply_markup(reply_markup=None)
        except TelegramBadRequest as exc:
            if "message is not modified" not in exc.message.casefold():
                raise
