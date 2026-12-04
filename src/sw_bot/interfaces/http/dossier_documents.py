"""Project approved dossier sections and read the authorized images used in exports."""

# Keep the optional Telegram presentation dependencies lazy, as in the dossier editor.
# pylint: disable=import-outside-toplevel

import asyncio

from PIL import Image, UnidentifiedImageError

from sw_bot.interfaces.documents.styled_dossier import prepare_image
from sw_bot.shared.errors.common import AccessDeniedError, EntityNotFoundById


def dossier_print_data(source: dict) -> tuple[dict, dict]:
    """Project approved dossier data for the editor preview and styled documents."""
    from sw_bot.interfaces.telegram.dossier_view import DOSSIER_CATEGORIES, render_dossier_category

    sections = {}
    for key in DOSSIER_CATEGORIES:
        title, _, body = str(render_dossier_category(key, source)).partition("\n\n")
        sections[key] = {"title": title, "lines": body.splitlines()}
    return sections, _cover_facts(source.get("profile", {}))


def _cover_facts(profile):
    """Keep the selectable cover details in display order and omit missing values."""
    facts = {}
    for key, label in {"village": "Деревня", "rank": "Ранг", "clan": "Клан", "age": "Возраст"}.items():
        value = profile.get(key)
        if isinstance(value, dict):
            value = value.get("name")
        if value is not None and value != "":
            facts[key] = f"{label} · {value}"
    return facts


async def require_dossier_image(attachments, telegram_id, character_id, attachment_id):
    """Check that an image belongs to this dossier rather than just being visible to the actor."""
    item = await attachments.get(telegram_id=telegram_id, attachment_id=attachment_id)
    if item.target_kind != "character" or item.target_id != character_id or not item.is_image:
        raise EntityNotFoundById(attachment_id, "attachment")


async def load_dossier_image(attachments, telegram_id, character_id, attachment_id):
    """Decode private gallery images after target and access checks."""
    await require_dossier_image(attachments, telegram_id, character_id, attachment_id)
    image = await attachments.download(telegram_id=telegram_id, attachment_id=attachment_id)
    try:
        return await asyncio.to_thread(prepare_image, image.content)
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError):
        raise EntityNotFoundById(attachment_id, "attachment") from None


async def dossier_images(attachments, telegram_id, character_id, design):
    """Resolve images referenced by the cover or a visible block.

    Keep the document exportable when a saved image was removed or the actor
    cannot access it anymore. Other storage failures still propagate.
    """
    images = {}
    visible = {design.portrait, design.background, design.emblem}
    visible.update(block.image for block in design.blocks if block.visible and block.kind == "image")
    for ref in sorted(visible - {None}):
        try:
            images[ref] = await load_dossier_image(attachments, telegram_id, character_id, int(ref))
        except (AccessDeniedError, EntityNotFoundById):
            continue
    return images
