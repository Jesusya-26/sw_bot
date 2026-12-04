"""Provide scoped attachment management in the administrator workspace."""

import asyncio
from dataclasses import dataclass
from typing import Annotated, Literal
from urllib.parse import quote, unquote

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, Field

from sw_bot.interfaces.documents.styled_dossier import prepare_image
from sw_bot.interfaces.http.player_access import PlayerIdentity
from sw_bot.interfaces.http.web_attachments import attachment_summary
from sw_bot.interfaces.http.web_http import PRIVATE, RecordId, read_upload
from sw_bot.shared.errors.common import AccessDeniedError, EntityNotFoundById

router = APIRouter(prefix="/app/admin/attachments", include_in_schema=False)
Target = Literal["character", "mission"]


@dataclass(frozen=True)
class AttachmentTarget:
    """Identify the gallery named in the route."""

    target: Target
    target_id: RecordId


class AttachmentPage(BaseModel):
    """Filter and paginate a single gallery."""

    kind: Literal["all", "image", "file"] = "all"
    cursor: int = Field(default=0, ge=0, lt=2**31)


@dataclass(frozen=True)
class UploadHeaders:
    """Read the filename and idempotency key supplied by the file picker."""

    name: Annotated[str, Header(alias="X-Attachment-Name", min_length=1, max_length=4096)]
    submission_key: Annotated[str, Header(alias="X-Submission-Key", min_length=1, max_length=96)]


async def _attachment_service(request, telegram_id):
    """Resolve the gallery service after checking the actor's current administrative role."""
    services = request.app.state.runtime.services
    actor = await services.identity.get_actor(telegram_id=telegram_id)
    if not (actor.is_superadmin or actor.admin_village_ids):
        raise AccessDeniedError(actor.user_id, "attachments")
    return services.attachments


async def _scoped_attachment(service, telegram_id, target, target_id, attachment_id):
    """Reject cross-target attachment selection before returning any metadata."""
    try:
        item = await service.get(telegram_id=telegram_id, attachment_id=attachment_id)
    except (AccessDeniedError, EntityNotFoundById):
        raise HTTPException(404, "Файл не найден.", headers=PRIVATE) from None
    if (item.target_kind, item.target_id) != (target, target_id):
        raise HTTPException(404, "Файл не найден.", headers=PRIVATE)
    return item


@router.get("/{target}/{target_id}")
async def list_files(
    request: Request,
    response: Response,
    telegram_id: PlayerIdentity,
    gallery: Annotated[AttachmentTarget, Depends()],
    filters: Annotated[AttachmentPage, Query()],
):
    """Read a page within the attachment service's normal access policy."""
    service = await _attachment_service(request, telegram_id)
    page = await service.list_for_target(
        telegram_id=telegram_id,
        target_kind=gallery.target,
        target_id=gallery.target_id,
        kind=filters.kind,
        cursor=filters.cursor,
    )
    response.headers.update(PRIVATE)
    return {
        "items": [attachment_summary(item) for item in page.items],
        "can_manage": page.can_manage,
        "next_cursor": page.next_cursor,
    }


@router.post("/{target}/{target_id}", status_code=201)
async def upload_file(
    request: Request,
    response: Response,
    telegram_id: PlayerIdentity,
    gallery: Annotated[AttachmentTarget, Depends()],
    upload: Annotated[UploadHeaders, Depends()],
):
    """Reuse upload validation, storage and subscription limits."""
    service = await _attachment_service(request, telegram_id)
    try:
        filename = unquote(upload.name, errors="strict")
    except UnicodeDecodeError:
        raise HTTPException(422, "Не удалось прочитать имя файла.", headers=PRIVATE) from None
    item = await service.upload(
        telegram_id=telegram_id,
        target_kind=gallery.target,
        target_id=gallery.target_id,
        content=await read_upload(request),
        filename=filename,
        submission_key=upload.submission_key,
    )
    response.headers.update(PRIVATE)
    return attachment_summary(item)


@router.get("/{target}/{target_id}/{attachment_id}")
async def download_file(
    request: Request,
    telegram_id: PlayerIdentity,
    gallery: Annotated[AttachmentTarget, Depends()],
    attachment_id: RecordId,
    preview: bool = False,
):
    """Return original bytes as a download or a decoded raster preview."""
    service = await _attachment_service(request, telegram_id)
    item = await _scoped_attachment(service, telegram_id, gallery.target, gallery.target_id, attachment_id)
    if preview and not item.is_image:
        raise HTTPException(404, "Изображение не найдено.", headers=PRIVATE)
    file = await service.download(telegram_id=telegram_id, attachment_id=attachment_id)
    if preview:
        try:
            content = await asyncio.to_thread(prepare_image, file.content)
        except (UnidentifiedImageError, Image.DecompressionBombError, OSError):
            raise HTTPException(404, "Изображение не найдено.", headers=PRIVATE) from None
        image_type = "image/png" if content.startswith(b"\x89PNG\r\n\x1a\n") else "image/jpeg"
        return Response(content, media_type=image_type, headers=PRIVATE)
    filename = quote(file.attachment.file_name, safe="")
    return Response(
        file.content,
        media_type="application/octet-stream",
        headers={**PRIVATE, "Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
    )


@router.delete("/{target}/{target_id}/{attachment_id}")
async def delete_file(
    request: Request,
    telegram_id: PlayerIdentity,
    target: Target,
    target_id: RecordId,
    attachment_id: RecordId,
):
    """Delete an attachment of the open character or mission."""
    service = await _attachment_service(request, telegram_id)
    await _scoped_attachment(service, telegram_id, target, target_id, attachment_id)
    await service.delete(telegram_id=telegram_id, attachment_id=attachment_id)
    return Response(status_code=204, headers=PRIVATE)


@router.post("/character/{target_id}/{attachment_id}/main")
async def set_portrait(request: Request, telegram_id: PlayerIdentity, target_id: RecordId, attachment_id: RecordId):
    """Set the character's main portrait after the same ownership checks."""
    service = await _attachment_service(request, telegram_id)
    await _scoped_attachment(service, telegram_id, "character", target_id, attachment_id)
    await service.set_main(telegram_id=telegram_id, attachment_id=attachment_id)
    return Response(status_code=204, headers=PRIVATE)
