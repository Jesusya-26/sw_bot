"""Publish and manage SHINOBIPASS content from the admin workspace."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator

from sw_bot.interfaces.http.web_http import PRIVATE, read_json_model
from sw_bot.interfaces.http.web_session import WebIdentity
from sw_bot.modules.shinobipass.access import aware
from sw_bot.shared.errors.common import EntityNotFoundById

router = APIRouter(prefix="/app/admin/publications", include_in_schema=False)
PublicationId = Annotated[int, Path(gt=0, lt=2**63)]


class Publication(BaseModel):
    """Fields for a literal publication with a retry-safe operation token."""

    model_config = ConfigDict(extra="forbid", strict=True)
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    body: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16_000)]
    kind: Literal["exclusive", "early_access"]
    operation_key: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{32}$")]
    feature_key: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_.-]{0,95}$")] | None = None

    @model_validator(mode="after")
    def validate_type(self):
        """Associate a feature key only with an early-access announcement."""
        if (self.kind == "early_access") != (self.feature_key is not None):
            raise ValueError("Invalid feature key.")
        return self


async def require_publication_admin(request: Request, telegram_id: WebIdentity):
    """Apply the same superadmin restriction as the admin navigation."""
    services = request.app.state.runtime.services
    actor = await services.identity.get_actor(telegram_id=telegram_id)
    if not actor.is_superadmin:
        raise HTTPException(403, "Управление публикациями доступно суперадминистраторам.", headers=PRIVATE)
    return telegram_id


PublicationAdmin = Annotated[int, Depends(require_publication_admin)]


def _content(request):
    """Resolve the publication service from the application runtime."""
    return request.app.state.runtime.services.shinobipass.content


def _publication(entry, *, detail=False):
    """Serialize a publication card, including its body only for the detail view."""
    result = {
        "id": str(entry["content_id"]),
        "title": entry["title"],
        "kind": entry["kind"],
        "released_at": aware(entry["released_at"]) if entry["released_at"] else None,
    }
    if detail:
        result.update(body=entry["body"], feature_key=entry["feature_key"], created_at=aware(entry["created_at"]))
    return result


@router.get("")
async def publications(
    request: Request,
    response: Response,
    telegram_id: PublicationAdmin,
    offset: Annotated[int, Query(ge=0, lt=2**31 - 10)] = 0,
):
    """Return a paginated list without including protected bodies."""
    response.headers.update(PRIVATE)
    entries = await _content(request).list(telegram_id=telegram_id, offset=offset, limit=11)
    return {"items": [_publication(entry) for entry in entries[:10]], "has_next": len(entries) > 10}


@router.get("/{publication_id}")
async def publication(
    request: Request, response: Response, telegram_id: PublicationAdmin, publication_id: PublicationId
):
    """Read the selected publication."""
    response.headers.update(PRIVATE)
    try:
        entry = await _content(request).get(telegram_id=telegram_id, content_id=publication_id)
    except EntityNotFoundById as failure:
        raise HTTPException(404, "Публикация не найдена.", headers=PRIVATE) from failure
    return _publication(entry, detail=True)


@router.post("")
async def publish(request: Request, response: Response, telegram_id: PublicationAdmin):
    """Publish a validated announcement with the supplied idempotency key."""
    response.headers.update(PRIVATE)
    fields = await read_json_model(request, Publication, maximum=210_000, invalid="Проверь поля публикации.")
    entry = await _content(request).publish(telegram_id=telegram_id, **fields.model_dump())
    return _publication(entry, detail=True)


@router.post("/{publication_id}/release", status_code=204)
async def release(request: Request, response: Response, telegram_id: PublicationAdmin, publication_id: PublicationId):
    """Make an early-access publication and its feature public."""
    response.headers.update(PRIVATE)
    try:
        await _content(request).release(telegram_id=telegram_id, content_id=publication_id)
    except EntityNotFoundById as failure:
        raise HTTPException(404, "Публикация не найдена.", headers=PRIVATE) from failure


@router.delete("/{publication_id}", status_code=204)
async def remove(request: Request, response: Response, telegram_id: PublicationAdmin, publication_id: PublicationId):
    """Remove a publication from circulation."""
    response.headers.update(PRIVATE)
    await _content(request).remove(telegram_id=telegram_id, content_id=publication_id)
