"""Serve the dossier section of the web app and its authenticated data."""

import asyncio
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request, Response

from sw_bot.application.ports.documents import MAX_DOCUMENT_BYTES
from sw_bot.interfaces.documents.styled_dossier import render_styled_dossier
from sw_bot.interfaces.http.dossier_documents import (
    dossier_images,
    dossier_print_data,
    load_dossier_image,
    require_dossier_image,
)
from sw_bot.interfaces.http.dossier_editor_schema import (
    PRESETS,
    Design,
    DesignCollection,
    default_design,
    image_ids,
)
from sw_bot.interfaces.http.web_assets import mini_app_page
from sw_bot.interfaces.http.web_delivery import deliver_dossier_document
from sw_bot.interfaces.http.web_http import PRIVATE, RecordId, read_json_model
from sw_bot.interfaces.http.web_session import WebIdentity

router = APIRouter(prefix="/app", include_in_schema=False)
INVALID_DESIGN = "Проверь настройки оформления и длину текста."


@router.get("/dossier")
async def editor_page():
    """Serve a data-free shell that can also be opened in a standalone browser."""
    return mini_app_page("dossier.html")


async def _data(request, character_id, telegram_id):
    """Load the approved dossier through the same access checks as the bot."""
    services = request.app.state.runtime.services
    saved = await services.shinobipass.appearance.editor(telegram_id=telegram_id, character_id=character_id)
    dossier = await services.character_queries.get_dossier(telegram_id=telegram_id, character_id=character_id)
    sections, facts = dossier_print_data(dossier.sections)
    return services, saved, dossier.name, sections, facts


@router.get("/dossier/characters/{character_id}")
async def load_editor(request: Request, character_id: RecordId, telegram_id: WebIdentity, response: Response):
    """Return the editable variants, approved dossier content and owned gallery.

    Older profiles without saved variants start from their configured defaults.
    Use the main gallery image as the initial cover when one is available.
    """
    services, saved, name, sections, facts = await _data(request, character_id, telegram_id)
    cursor = 0
    gallery = []
    while cursor is not None:
        page = await services.attachments.list_for_target(
            telegram_id=telegram_id,
            target_kind="character",
            target_id=character_id,
            kind="image",
            cursor=cursor,
        )
        gallery.extend(
            {"id": str(item.attachment_id), "name": item.file_name, "main": item.is_main} for item in page.items
        )
        cursor = page.next_cursor
    has_saved_design = bool(saved.get("designs"))
    designs = saved["designs"] if has_saved_design else [default_design(saved).model_dump(mode="json")]
    if not has_saved_design:
        designs[0]["portrait"] = next((item["id"] for item in gallery if item["main"]), None)
    await services.shinobipass.appearance.editor(telegram_id=telegram_id, character_id=character_id)
    response.headers.update(PRIVATE)
    return {
        "name": name,
        "sections": sections,
        "facts": facts,
        "gallery": gallery,
        "presets": PRESETS,
        "revision": saved.get("editor_revision", 0),
        "designs": designs,
        "has_saved_design": has_saved_design,
        "use_default": saved.get("use_default", False),
    }


@router.put("/dossier/characters/{character_id}")
async def save_editor(request: Request, character_id: RecordId, telegram_id: WebIdentity, response: Response):
    """Persist all design variants as a single revision-checked change.

    Validate newly selected images against the dossier's gallery before saving.
    Existing references may remain when an older image is no longer available.
    """
    services = request.app.state.runtime.services
    owner = services.shinobipass.appearance
    saved = await owner.editor(telegram_id=telegram_id, character_id=character_id)
    collection = await read_json_model(request, DesignCollection, maximum=2_100_000, invalid=INVALID_DESIGN)
    existing = {ref for item in saved.get("designs", []) for ref in image_ids(Design.model_validate(item))}
    selected = set().union(*(image_ids(item) for item in collection.designs))
    for ref in selected - existing:
        await require_dossier_image(services.attachments, telegram_id, character_id, int(ref))
    revision = await owner.save_designs(
        telegram_id=telegram_id,
        character_id=character_id,
        revision=collection.revision,
        designs=[item.model_dump(mode="json") for item in collection.designs],
        use_default=collection.use_default,
    )
    response.headers.update(PRIVATE)
    return {"revision": revision}


@router.get("/dossier/characters/{character_id}/images/{attachment_id}")
async def editor_image(request: Request, character_id: RecordId, attachment_id: RecordId, telegram_id: WebIdentity):
    """Keep original storage private and send only a normalized image."""
    services = request.app.state.runtime.services
    owner = services.shinobipass.appearance
    await owner.editor(telegram_id=telegram_id, character_id=character_id)
    content = await load_dossier_image(services.attachments, telegram_id, character_id, attachment_id)
    await owner.editor(telegram_id=telegram_id, character_id=character_id)
    media_type = "image/png" if content.startswith(b"\x89PNG\r\n\x1a\n") else "image/jpeg"
    return Response(content, media_type=media_type, headers=PRIVATE)


@router.post("/dossier/characters/{character_id}/pdf")
async def editor_pdf(request: Request, character_id: RecordId, telegram_id: WebIdentity, send_to_chat: bool = False):
    """Render the submitted design, including unsaved changes, as a private PDF.

    Recheck character access after rendering. Return an attachment for browser
    download or deliver it to the authenticated user's private bot chat.
    """
    services, _, name, sections, facts = await _data(request, character_id, telegram_id)
    design = await read_json_model(request, Design, maximum=270_000, invalid=INVALID_DESIGN)
    images = await dossier_images(services.attachments, telegram_id, character_id, design)
    content = await asyncio.to_thread(render_styled_dossier, design, name, sections, facts, images)
    if len(content) > MAX_DOCUMENT_BYTES:
        raise HTTPException(422, "PDF получился слишком большим. Убери несколько иллюстраций.")
    await services.shinobipass.appearance.editor(telegram_id=telegram_id, character_id=character_id)
    file_name = f"Досье {name[:80]}.pdf"
    if send_to_chat:
        await deliver_dossier_document(telegram_id, content, file_name)
        return Response(status_code=204, headers=PRIVATE)
    filename = quote(file_name, safe="")
    return Response(
        content,
        media_type="application/pdf",
        headers={**PRIVATE, "Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
    )
