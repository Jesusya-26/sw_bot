"""Project the published dossier design into its owner's cabinet."""

from pydantic import ValidationError

from sw_bot.interfaces.http.dossier_editor_schema import (
    PRESETS,
    SECTION_ORDER,
    Block,
    Design,
    default_design,
    image_ids,
)


def published_design(saved: dict) -> Design | None:
    """Select the same published variant for the cabinet and its documents."""
    if saved.get("use_default"):
        return None
    variants = saved.get("designs")
    try:
        if variants:
            return Design.model_validate(variants[0])
        if saved.get("theme") in PRESETS:
            return default_design(saved)
    except ValidationError:
        pass
    return None


def default_cabinet_design(main_attachment_id: int | None) -> Design:
    """Use the cabinet's built-in theme, cover and canonical section order."""
    return Design(
        paper="#1b1d26",
        ink="#f4f1f5",
        accent="#ed8a93",
        typeface="serif",
        cover_fields=["village", "rank", "clan", "age"],
        portrait=str(main_attachment_id) if main_attachment_id is not None else None,
        blocks=[Block(kind="section", section=section) for section in SECTION_ORDER],
    )


async def cabinet_appearance(services, telegram_id: int, character_id: int) -> dict | None:
    """Return the first saved variant for the currently owned character."""
    current = await services.character_queries.get_current(telegram_id=telegram_id)
    if current is None or current.character_id != character_id:
        return None
    saved = await services.shinobipass.appearance.editor(telegram_id=telegram_id, character_id=character_id)
    design = published_design(saved)
    if design is None:
        return None
    result = design.model_dump(mode="json")
    if references := image_ids(design):
        owned = await _owned_gallery_images(services.attachments, telegram_id, character_id, references)
        for field in ("portrait", "background", "emblem"):
            if result[field] not in owned:
                result[field] = None
        for block in result["blocks"]:
            if block["image"] not in owned:
                block["image"] = None
    return result


async def _owned_gallery_images(attachments, telegram_id, character_id, references):
    """Resolve saved image IDs against ready images of the same character."""
    owned = set()
    cursor = 0
    while cursor is not None and owned != references:
        page = await attachments.list_for_target(
            telegram_id=telegram_id, target_kind="character", target_id=character_id, kind="image", cursor=cursor
        )
        owned.update(
            references.intersection(
                str(item.attachment_id)
                for item in page.items
                if item.is_image and item.target_kind == "character" and item.target_id == character_id
            )
        )
        cursor = page.next_cursor
    return owned
