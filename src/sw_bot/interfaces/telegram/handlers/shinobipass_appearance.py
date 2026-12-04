"""Edit a member character's bounded theme and literal presentation fields."""

import os
from urllib.parse import urlencode, urlsplit, urlunsplit

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.interfaces.telegram.controls import number, send
from sw_bot.interfaces.telegram.style import card
from sw_bot.interfaces.telegram.text import send_text
from sw_bot.messages import text as copy_text
from sw_bot.modules.shinobipass.appearance import THEMES

from .shinobipass_common import begin, clear_form

_THEME_LABELS = {
    "standard": copy_text("shinobipass.theme.standard"),
    "scroll": copy_text("shinobipass.theme.scroll"),
    "shadow": copy_text("shinobipass.theme.shadow"),
    "flame": copy_text("shinobipass.theme.flame"),
}


def _editor_url(character_id):
    """Use the configured HTTPS entry point for the current character."""
    url = urlsplit(os.getenv("DOSSIER_EDITOR_URL", ""))
    if url.scheme != "https" or not url.hostname or url.username or url.query or url.fragment:
        return None
    return urlunsplit(
        (url.scheme, url.netloc, url.path.rstrip("/") or "/app/dossier", urlencode({"character": character_id}), "")
    )


async def show(message, services, telegram_id, character_id):
    """Recheck ownership and membership before showing an appearance editor."""
    values = await services.shinobipass.appearance.get(
        telegram_id=telegram_id, character_id=character_id, for_edit=True
    ) or {"theme": "standard", "title": "", "tagline": ""}
    await clear_form(services, telegram_id)
    editor_url = _editor_url(character_id)
    if editor_url and getattr(getattr(message, "chat", None), "type", None) == "private":
        rows = [
            [InlineKeyboardButton(text=copy_text("shinobipass.editor.open"), web_app=WebAppInfo(url=editor_url))],
            [InlineKeyboardButton(text=copy_text("common.back"), callback_data=f"sw:char:{character_id}")],
        ]
        await send_text(
            message,
            card(copy_text("shinobipass.appearance"), copy_text("shinobipass.editor.description")),
            InlineKeyboardMarkup(inline_keyboard=rows),
        )
        return
    body = copy_text(
        "shinobipass.appearance_summary",
        theme=_THEME_LABELS[values["theme"]],
        title=values["title"] or "—",
        tagline=values["tagline"] or "—",
    )
    rows = [
        [(_THEME_LABELS[theme], f"sw:pass:theme:{character_id}:{theme}") for theme in THEMES[:2]],
        [(_THEME_LABELS[theme], f"sw:pass:theme:{character_id}:{theme}") for theme in THEMES[2:]],
        [
            (copy_text("shinobipass.edit_title"), f"sw:pass:field:{character_id}:title"),
            (copy_text("shinobipass.edit_tagline"), f"sw:pass:field:{character_id}:tagline"),
        ],
        [(copy_text("common.back"), f"sw:char:{character_id}")],
    ]
    await send(message, card(copy_text("shinobipass.appearance"), body), rows)


async def callback(message, services, telegram_id, parts):
    """Handle explicit appearance choices; no gameplay fields enter this form."""
    action = parts[0]
    if action == "appearance" and len(parts) == 2:
        await show(message, services, telegram_id, number(parts[1]))
    elif action == "theme" and len(parts) == 3 and parts[2] in THEMES:
        character_id = number(parts[1])
        current = await services.shinobipass.appearance.get(
            telegram_id=telegram_id, character_id=character_id, for_edit=True
        ) or {"title": "", "tagline": ""}
        await services.shinobipass.appearance.set(
            telegram_id=telegram_id,
            character_id=character_id,
            theme=parts[2],
            title=current["title"],
            tagline=current["tagline"],
        )
        await show(message, services, telegram_id, character_id)
    elif action == "field" and len(parts) == 3 and parts[2] in {"title", "tagline"}:
        character_id = number(parts[1])
        await services.shinobipass.appearance.get(telegram_id=telegram_id, character_id=character_id, for_edit=True)
        prompt = {"title": copy_text("shinobipass.prompt.title"), "tagline": copy_text("shinobipass.prompt.tagline")}[
            parts[2]
        ]
        await begin(
            services,
            telegram_id,
            "pass_appearance_input",
            {"character_id": character_id, "field": parts[2]},
            prompt=prompt,
        )
        await send(
            message,
            card(copy_text("shinobipass.appearance"), prompt),
            [[(copy_text("common.back"), f"sw:pass:appearance:{character_id}")]],
        )
    else:
        return False
    return True


async def input_message(message, services, telegram_id, state):
    """Store one bounded literal field and return to the editor."""
    value = message.text
    if not isinstance(value, str):
        raise ApplicationValidationError(copy_text("shinobipass.text_required"))
    data = state.payload
    current = await services.shinobipass.appearance.get(
        telegram_id=telegram_id, character_id=data["character_id"], for_edit=True
    ) or {"theme": "standard", "title": "", "tagline": ""}
    values = {key: current[key] for key in ("theme", "title", "tagline")}
    values[data["field"]] = "" if value.strip() == "-" else value.strip()
    await services.shinobipass.appearance.set(telegram_id=telegram_id, character_id=data["character_id"], **values)
    await show(message, services, telegram_id, data["character_id"])
