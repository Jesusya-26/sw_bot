"""Transport helpers shared by cards, forms and callback routes."""

from sw_bot.interfaces.telegram.presentation import inline
from sw_bot.interfaces.telegram.text import send_text
from sw_bot.messages import text as copy_text


def number(value: str) -> int:
    """Read a positive, signed-bigint identifier from a callback segment."""
    if not value.isascii() or not value.isdecimal() or not 0 < int(value) < 2**63:
        raise ValueError("invalid identifier")
    return int(value)


def version_number(value: str) -> int:
    """Read a nonnegative version or page number from a callback segment."""
    if not value.isascii() or not value.isdecimal() or len(value) > 19 or int(value) >= 2**63:
        raise ValueError("invalid version")
    return int(value)


async def send(message, text, rows=None, *, workspace_view=None):
    """Send a card and attach its navigation to the final chunk."""
    options = {"workspace_view": workspace_view} if workspace_view is not None else {}
    await send_text(message, text or copy_text("text.send_text.text_01"), inline(rows) if rows else None, **options)
