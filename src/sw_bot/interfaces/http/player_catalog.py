"""Read-only catalog routes for SHINOBIPASS members."""

from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, Field

from sw_bot.interfaces.http.player_access import PlayerIdentity
from sw_bot.interfaces.http.web_http import PRIVATE

router = APIRouter(prefix="/app/player/reference", include_in_schema=False)
Kind = Literal["item", "combat", "social", "clan", "element"]


class CatalogFilters(BaseModel):
    """Describe the search, category and order of catalog entries."""

    q: str = Field(default="", max_length=100)
    offset: int = Field(default=0, ge=0, lt=2**31)
    category: str | None = Field(default=None, max_length=32)
    sort: Literal["asc", "desc"] = "asc"


@router.get("/{kind}")
async def entries(
    request: Request,
    response: Response,
    telegram_id: PlayerIdentity,
    kind: Kind,
    filters: Annotated[CatalogFilters, Query()],
):
    """Page through visible definitions, without exposing restricted names or counts."""
    response.headers.update(PRIVATE)
    return await request.app.state.runtime.services.catalogs.browse_player(
        telegram_id=telegram_id,
        kind=kind,
        query=filters.q.strip(),
        offset=filters.offset,
        category=filters.category,
        sort=filters.sort,
    )


@router.get("/{kind}/{entry_id}")
async def detail(
    request: Request,
    response: Response,
    telegram_id: PlayerIdentity,
    kind: Kind,
    entry_id: Annotated[int, Path(gt=0, lt=2**63)],
):
    """Respond identically for missing and hidden definitions."""
    response.headers.update(PRIVATE)
    entry = await request.app.state.runtime.services.catalogs.get_player_entry(
        telegram_id=telegram_id, kind=kind, entry_id=entry_id
    )
    if entry is None:
        raise HTTPException(404, "Запись недоступна.", headers=PRIVATE)
    return entry
