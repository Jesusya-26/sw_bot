"""Read an active player's dossier and manage its private files."""

# The report renderer is imported lazily in the editor and the player workspace.
# pylint: disable=import-outside-toplevel

import asyncio
from typing import Annotated, Literal
from urllib.parse import quote, unquote

from fastapi import APIRouter, Header, HTTPException, Path, Query, Request, Response
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, StringConstraints

from sw_bot.application.ports.documents import MAX_DOCUMENT_BYTES
from sw_bot.interfaces.documents.styled_dossier import prepare_image, render_styled_dossier
from sw_bot.interfaces.http.dossier_documents import dossier_images, dossier_print_data
from sw_bot.interfaces.http.player_access import PlayerIdentity
from sw_bot.interfaces.http.player_appearance import cabinet_appearance, default_cabinet_design, published_design
from sw_bot.interfaces.http.player_dossier_content import dossier_profile, dossier_sections
from sw_bot.interfaces.http.player_requests import PlayerCommand
from sw_bot.interfaces.http.web_attachments import attachment_summary
from sw_bot.interfaces.http.web_delivery import deliver_dossier_document
from sw_bot.interfaces.http.web_http import PRIVATE, read_json_model, read_upload
from sw_bot.modules.characters.exports import exported_dossier
from sw_bot.shared.errors.common import AccessDeniedError, EntityNotFoundById

router = APIRouter(prefix="/app/player", include_in_schema=False)
AttachmentId = Annotated[int, Path(gt=0, lt=2**63)]
AttachmentCursor = Annotated[int, Query(ge=0, lt=2**31)]


class WalletTransferCommand(PlayerCommand):
    """Accept just the direction and whole ryo for a transfer between owned accounts."""

    direction: Literal["deposit", "withdraw"]
    amount_ryo: Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{0,18}$")]


class PresentationCommand(BaseModel):
    """Set whether the player's dossier is shown with spoilers."""

    enabled: bool


@router.post("/dossier/presentation")
async def set_presentation(request: Request, response: Response, telegram_id: PlayerIdentity):
    """Change the current viewer's presentation preference in both interfaces."""
    command = await read_json_model(request, PresentationCommand, maximum=256, invalid="Укажите режим показа.")
    enabled = await _services(request).identity.set_presentation_mode(telegram_id=telegram_id, enabled=command.enabled)
    response.headers.update(PRIVATE)
    return {"enabled": enabled}


@router.post("/wallet/transfer")
async def transfer_wallet(request: Request, response: Response, telegram_id: PlayerIdentity):
    """Move money within the active character's accounts in one transaction."""
    response.headers.update(PRIVATE)
    command = await read_json_model(
        request, WalletTransferCommand, maximum=2048, invalid="Проверь направление и сумму перевода."
    )
    return await _services(request).wallet_transfers.transfer(
        telegram_id=telegram_id,
        character_id=int(command.character_id),
        direction=command.direction,
        amount_ryo=int(command.amount_ryo),
        submission_key=command.submission_key,
    )


def _services(request: Request):
    """Use the application services shared with the Telegram bot."""
    return request.app.state.runtime.services


async def _current(services, telegram_id):
    """Resolve the active character by ownership, regardless of wider staff visibility."""
    return await services.character_queries.get_current(telegram_id=telegram_id)


async def _is_current(services, telegram_id, character_id):
    """Confirm that the same character is active before delivering a projection."""
    current = await _current(services, telegram_id)
    return current is not None and current.character_id == character_id


@router.get("/dossier")
async def get_dossier(request: Request, telegram_id: PlayerIdentity, response: Response):
    """Return the current player's dossier, or an empty state for a player without a character."""
    response.headers.update(PRIVATE)
    services = _services(request)
    current = await _current(services, telegram_id)
    if current is None:
        return {"character": None}
    character_id = current.character_id
    dossier = await services.character_queries.get_dossier(telegram_id=telegram_id, character_id=character_id)
    if dossier.status != "active":
        return {"character": None}
    presentation_mode = await services.identity.get_presentation_mode(telegram_id=telegram_id)
    sections = dossier.sections
    gallery = await services.attachments.list_for_target(
        telegram_id=telegram_id, target_kind="character", target_id=character_id, kind="image", limit=1
    )
    appearance = await cabinet_appearance(services, telegram_id, character_id)
    model = await services.character_models.player_model(telegram_id=telegram_id, character_id=character_id)
    if not await _is_current(services, telegram_id, character_id):
        return {"character": None}
    return {
        "character": {
            "id": str(character_id),
            "name": dossier.name,
            "profile_version": dossier.profile_version,
            "presentation_mode": presentation_mode,
            "profile": dossier_profile(sections["profile"]),
            "sections": dossier_sections(sections),
            "appearance": appearance,
            "has_model": model is not None,
            "portrait_id": str(gallery.main_attachment_id) if gallery.main_attachment_id is not None else None,
        }
    }


@router.get("/dossier/export/{file_format}")
async def export_dossier(request: Request, file_format: Literal["txt", "pdf", "docx"], telegram_id: PlayerIdentity):
    """Download the dossier file for the player's active character."""
    document = await _dossier_document(request, telegram_id, file_format)
    filename = quote(document.filename, safe="")
    return Response(
        document.content,
        media_type=document.mime,
        headers={**PRIVATE, "Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
    )


@router.post("/dossier/export/{file_format}/send")
async def send_dossier(request: Request, file_format: Literal["txt", "pdf", "docx"], telegram_id: PlayerIdentity):
    """Deliver the current dossier to the verified account's private bot chat."""
    document = await _dossier_document(request, telegram_id, file_format)
    await deliver_dossier_document(telegram_id, document.content, document.filename)
    return Response(status_code=204, headers=PRIVATE)


async def _dossier_document(request, telegram_id, file_format):
    """Share the active-character checks for download and Telegram delivery."""
    services = _services(request)
    current = await _current(services, telegram_id)
    unavailable = "Активное досье не найдено."
    if current is None:
        raise HTTPException(404, unavailable, headers=PRIVATE)
    character_id = current.character_id
    try:
        if file_format == "txt":
            document = await services.dossier_exports.export(
                telegram_id=telegram_id, character_id=character_id, format=file_format
            )
        else:
            document = await _styled_dossier_document(services, telegram_id, character_id, file_format, unavailable)
    except (AccessDeniedError, EntityNotFoundById):
        raise HTTPException(404, unavailable, headers=PRIVATE) from None
    if not await _is_current(services, telegram_id, character_id):
        raise HTTPException(404, unavailable, headers=PRIVATE)
    return document


async def _styled_dossier_document(services, telegram_id, character_id, file_format, unavailable):
    """Render the active cabinet design without reusing the plain dossier cache."""
    dossier = await services.character_queries.get_dossier(telegram_id=telegram_id, character_id=character_id)
    if dossier.status != "active":
        raise HTTPException(404, unavailable, headers=PRIVATE)
    appearance = services.shinobipass.appearance
    published = published_design(await appearance.editor(telegram_id=telegram_id, character_id=character_id))
    design = published
    if design is None:
        gallery = await services.attachments.list_for_target(
            telegram_id=telegram_id, target_kind="character", target_id=character_id, kind="image", limit=1
        )
        design = default_cabinet_design(gallery.main_attachment_id)
    content = await _render_dossier(services.attachments, telegram_id, dossier, design, file_format)
    current = await services.character_queries.get_dossier(telegram_id=telegram_id, character_id=character_id)
    latest = published_design(await appearance.editor(telegram_id=telegram_id, character_id=character_id))
    if current.status != "active":
        raise HTTPException(404, unavailable, headers=PRIVATE)
    if current != dossier or latest != published:
        raise HTTPException(409, "Досье изменилось во время подготовки файла. Попробуй ещё раз.", headers=PRIVATE)
    return exported_dossier(dossier.name, file_format, content)


async def _render_dossier(attachments, telegram_id, dossier, design, file_format):
    """Render the printable sections and gallery images within the export size limit."""
    sections, facts = dossier_print_data(dossier.sections)
    images = await dossier_images(attachments, telegram_id, dossier.character_id, design)
    renderer = render_styled_dossier
    if file_format == "docx":
        from sw_bot.interfaces.documents.styled_dossier_word import render_styled_word_dossier

        renderer = render_styled_word_dossier
    content = await asyncio.to_thread(renderer, design, dossier.name, sections, facts, images)
    if len(content) > MAX_DOCUMENT_BYTES:
        raise HTTPException(422, "Файл получился слишком большим. Убери несколько иллюстраций.", headers=PRIVATE)
    return content


@router.get("/attachments")
async def list_attachments(
    request: Request, telegram_id: PlayerIdentity, response: Response, cursor: AttachmentCursor = 0
):
    """Page through ready files of the active character only."""
    response.headers.update(PRIVATE)
    services = _services(request)
    current = await _current(services, telegram_id)
    if current is None:
        return {"items": [], "next_cursor": None}
    page = await services.attachments.list_for_target(
        telegram_id=telegram_id, target_kind="character", target_id=current.character_id, cursor=cursor
    )
    if not await _is_current(services, telegram_id, current.character_id):
        return {"items": [], "next_cursor": None}
    return {"items": [attachment_summary(item) for item in page.items], "next_cursor": page.next_cursor}


async def _download(services, telegram_id, attachment_id, *, image=False):
    """Check exact gallery membership before requesting bytes from private storage."""
    current = await _current(services, telegram_id)
    if current is None:
        raise HTTPException(404, "Файл не найден.")
    try:
        item = await services.attachments.get(telegram_id=telegram_id, attachment_id=attachment_id)
    except (AccessDeniedError, EntityNotFoundById):
        raise HTTPException(404, "Файл не найден.") from None
    if item.target_kind != "character" or item.target_id != current.character_id or (image and not item.is_image):
        raise HTTPException(404, "Файл не найден.")
    download = await services.attachments.download(telegram_id=telegram_id, attachment_id=attachment_id)
    return current.character_id, download


@router.get("/attachments/{attachment_id}")
async def download_attachment(request: Request, attachment_id: AttachmentId, telegram_id: PlayerIdentity):
    """Send the original as a download after checking current ownership."""
    services = _services(request)
    character_id, download = await _download(services, telegram_id, attachment_id)
    if not await _is_current(services, telegram_id, character_id):
        raise HTTPException(404, "Файл не найден.")
    filename = quote(download.attachment.file_name, safe="")
    return Response(
        download.content,
        media_type="application/octet-stream",
        headers={**PRIVATE, "Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
    )


@router.get("/attachments/{attachment_id}/image")
async def attachment_image(request: Request, attachment_id: AttachmentId, telegram_id: PlayerIdentity):
    """Preview only safe raster re-encodings of the active character's images."""
    services = _services(request)
    character_id, download = await _download(services, telegram_id, attachment_id, image=True)
    try:
        content = await asyncio.to_thread(prepare_image, download.content)
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError):
        raise HTTPException(404, "Изображение не найдено.") from None
    if not await _is_current(services, telegram_id, character_id):
        raise HTTPException(404, "Изображение не найдено.")
    media_type = "image/png" if content.startswith(b"\x89PNG\r\n\x1a\n") else "image/jpeg"
    return Response(content, media_type=media_type, headers=PRIVATE)


@router.post("/attachments", status_code=201)
async def upload_attachment(
    request: Request,
    telegram_id: PlayerIdentity,
    response: Response,
    name: Annotated[str, Header(alias="X-Attachment-Name", min_length=1, max_length=4096)],
    submission_key: Annotated[str, Header(alias="X-Submission-Key", min_length=1, max_length=96)],
):
    """Use the existing attachment validation, ownership policy, quotas and retry behavior."""
    services = _services(request)
    current = await _current(services, telegram_id)
    if current is None:
        raise HTTPException(404, "У вас нет активного персонажа.")
    try:
        filename = unquote(name, errors="strict")
    except UnicodeDecodeError:
        raise HTTPException(422, "Не удалось прочитать имя файла.") from None
    content = await read_upload(request)
    if not await _is_current(services, telegram_id, current.character_id):
        raise HTTPException(409, "Активный персонаж изменился. Обновите галерею.")
    item = await services.attachments.upload(
        telegram_id=telegram_id,
        target_kind="character",
        target_id=current.character_id,
        content=content,
        filename=filename,
        submission_key=submission_key,
    )
    response.headers.update(PRIVATE)
    return attachment_summary(item)
