"""Native Mini App routes for model management and private player viewing."""

from typing import Annotated
from urllib.parse import unquote

from fastapi import APIRouter, Header, HTTPException, Path, Query, Request, Response
from pydantic import UUID4, BaseModel, ConfigDict, Field
from starlette.requests import ClientDisconnect

from sw_bot.application.ports.documents import MAX_MODEL_BYTES
from sw_bot.interfaces.http.player_access import PlayerIdentity
from sw_bot.interfaces.http.web_assets import mini_app_page
from sw_bot.interfaces.http.web_http import PRIVATE, RecordId, read_json_model, read_upload
from sw_bot.modules.characters.model_uploads import PART_BYTES, ModelUpload

router = APIRouter(prefix="/app", include_in_schema=False)
Revision = Annotated[int, Query(gt=0, lt=2**31)]
PartIndex = Annotated[int, Path(ge=0, lt=MAX_MODEL_BYTES // PART_BYTES)]


class UploadStart(BaseModel):
    """Begin or resume one upload for the selected model revision."""

    model_config = ConfigDict(extra="forbid", strict=True)
    upload_id: UUID4
    filename: Annotated[str, Field(min_length=1, max_length=255)]
    byte_size: Annotated[int, Field(gt=0, le=MAX_MODEL_BYTES)]
    revision: Annotated[int, Field(ge=0, lt=2**31 - 1)]


class Visibility(BaseModel):
    """Change visibility against the selected record revision."""

    model_config = ConfigDict(extra="forbid", strict=True)
    enabled: bool
    revision: Annotated[int, Field(gt=0, lt=2**31 - 1)]


def _service(request):
    """Get the process-owned application service."""
    return request.app.state.runtime.services.character_models


def _glb(data):
    """Return only authorized bytes without cacheable or public object URLs."""
    return Response(data, media_type="model/gltf-binary", headers=PRIVATE)


async def _read_model_bytes(request, max_bytes):
    """Treat an interrupted transfer as a retryable request, not an internal error."""
    try:
        return await read_upload(request, max_bytes=max_bytes)
    except ClientDisconnect:
        raise HTTPException(408, "Передача оборвалась. Повтори загрузку.", headers=PRIVATE) from None


@router.get("/admin/models")
async def admin_models_page():
    """Serve a shell that reads model data through authenticated API calls."""
    return mini_app_page("admin-models.html", model_viewer=True)


@router.get("/admin/characters/{character_id}/model")
# pylint: disable-next=unused-argument
async def character_model_page(character_id: RecordId):
    """Open model controls from the selected character without a second roster."""
    return mini_app_page("admin-models.html", model_viewer=True)


@router.get("/admin/models/characters")
async def list_characters(
    request: Request,
    response: Response,
    telegram_id: PlayerIdentity,
    q: Annotated[str, Query(max_length=100)] = "",
):
    """Suggest active characters the administrator can manage."""
    response.headers.update(PRIVATE)
    return {
        "characters": await _service(request).list_targets(telegram_id=telegram_id, query=q),
        "max_model_bytes": MAX_MODEL_BYTES,
    }


@router.get("/admin/models/characters/{character_id}")
async def model_settings(request: Request, response: Response, telegram_id: PlayerIdentity, character_id: RecordId):
    """Read current settings for the selected character."""
    response.headers.update(PRIVATE)
    settings = await _service(request).admin_model(telegram_id=telegram_id, character_id=character_id)
    return {**settings, "max_model_bytes": MAX_MODEL_BYTES}


@router.put("/admin/models/characters/{character_id}")
# pylint: disable-next=too-many-arguments,too-many-positional-arguments
async def upload_model(
    request: Request,
    response: Response,
    telegram_id: PlayerIdentity,
    character_id: RecordId,
    name: Annotated[str, Header(alias="X-Model-Name", min_length=1, max_length=4096)],
    revision: Annotated[int, Header(alias="X-Model-Revision", ge=0, lt=2**31 - 1)],
):
    """Upload an embedded GLB after checking the actor's scope."""
    service = _service(request)
    await service.admin_model(telegram_id=telegram_id, character_id=character_id)
    try:
        filename = unquote(name, errors="strict")
    except UnicodeDecodeError:
        raise HTTPException(422, "Не удалось прочитать имя модели.", headers=PRIVATE) from None
    content = await _read_model_bytes(request, MAX_MODEL_BYTES)
    response.headers.update(PRIVATE)
    return {
        "model": await service.replace(
            telegram_id=telegram_id,
            character_id=character_id,
            content=content,
            filename=filename,
            revision=revision,
        )
    }


@router.post("/admin/models/characters/{character_id}/uploads")
async def begin_upload(request: Request, telegram_id: PlayerIdentity, character_id: RecordId, response: Response):
    """Return where the client should start sending file chunks."""
    data = await read_json_model(request, UploadStart, maximum=4096, invalid="Проверь имя и размер файла модели.")
    response.headers.update(PRIVATE)
    return await _service(request).begin_upload(
        telegram_id=telegram_id,
        character_id=character_id,
        command=ModelUpload(str(data.upload_id), data.filename, data.byte_size, data.revision),
    )


@router.put("/admin/models/characters/{character_id}/uploads/{upload_id}/parts/{index}")
# pylint: disable-next=too-many-arguments,too-many-positional-arguments
async def receive_part(
    request: Request,
    telegram_id: PlayerIdentity,
    character_id: RecordId,
    upload_id: UUID4,
    index: PartIndex,
    response: Response,
):
    """Acknowledge a small file chunk after it has been committed."""
    content = await _read_model_bytes(request, PART_BYTES)
    response.headers.update(PRIVATE)
    return await _service(request).upload_part(
        telegram_id=telegram_id,
        character_id=character_id,
        upload_id=str(upload_id),
        index=index,
        content=content,
    )


@router.post("/admin/models/characters/{character_id}/uploads/{upload_id}/finish")
async def finish_upload(
    request: Request,
    telegram_id: PlayerIdentity,
    character_id: RecordId,
    upload_id: UUID4,
    response: Response,
):
    """Validate and publish the complete model in a single operation."""
    response.headers.update(PRIVATE)
    return {
        "model": await _service(request).finish_upload(
            telegram_id=telegram_id,
            character_id=character_id,
            upload_id=str(upload_id),
        )
    }


@router.patch("/admin/models/characters/{character_id}")
async def change_visibility(request: Request, response: Response, telegram_id: PlayerIdentity, character_id: RecordId):
    """Toggle visibility for a saved model without deleting it."""
    command = await read_json_model(request, Visibility, maximum=1024, invalid="Выбери, видна ли модель игроку.")
    response.headers.update(PRIVATE)
    return {
        "model": await _service(request).set_visibility(
            telegram_id=telegram_id,
            character_id=character_id,
            enabled=command.enabled,
            revision=command.revision,
        )
    }


@router.get("/admin/models/characters/{character_id}/content")
async def admin_preview(request: Request, telegram_id: PlayerIdentity, character_id: RecordId, revision: Revision):
    """Preview the current file regardless of its player visibility."""
    return _glb(
        await _service(request).admin_content(
            telegram_id=telegram_id,
            character_id=character_id,
            revision=revision,
        )
    )


@router.get("/player/model")
async def player_model(request: Request, response: Response, telegram_id: PlayerIdentity):
    """Describe a model only for an active member's own character."""
    response.headers.update(PRIVATE)
    return {"model": await _service(request).player_model(telegram_id=telegram_id)}


@router.get("/player/model/{character_id}/content")
async def player_model_content(
    request: Request, telegram_id: PlayerIdentity, character_id: RecordId, revision: Revision
):
    """Return the visible, current model for the authenticated character."""
    return _glb(
        await _service(request).player_content(
            telegram_id=telegram_id,
            character_id=character_id,
            revision=revision,
        )
    )
