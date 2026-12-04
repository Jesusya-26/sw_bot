"""Manage feature definitions and assign them by character name in the Mini App."""

from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from sw_bot.interfaces.http.player_access import PlayerIdentity
from sw_bot.interfaces.http.web_http import PRIVATE, read_json_model

router = APIRouter(prefix="/features", include_in_schema=False)
FeatureType = Literal["unique_talent", "injury", "seal", "curse", "blessing", "title", "other"]
FeatureId = Annotated[int, Path(gt=0, lt=2**63)]
Identity = Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{0,18}$")]
Revision = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
Search = Annotated[str, Query(max_length=256)]


class FeatureFilters(BaseModel):
    """Filter feature definitions by name and category."""

    query: str = Field(default="", max_length=256)
    feature_type: FeatureType | None = None
    offset: int = Field(default=0, ge=0, lt=2**31)


class FeaturePatch(BaseModel):
    """Keep the submitted definition, expected version and exact assignment set together."""

    model_config = ConfigDict(extra="forbid", strict=True)
    definition_id: Identity | None = None
    revision: Revision | None = None
    name: Annotated[str, StringConstraints(min_length=1, max_length=256, strip_whitespace=True, pattern=r"^[^\x00]*$")]
    description: Annotated[
        str, StringConstraints(min_length=1, max_length=10_000, strip_whitespace=True, pattern=r"^[^\x00]*$")
    ]
    feature_type: FeatureType
    character_ids: list[Identity] = Field(max_length=10_000)

    @model_validator(mode="after")
    def check_target(self):
        """Require the original revision for edits and reject out-of-range references."""
        if (self.definition_id is None) != (self.revision is None) or any(
            int(value) >= 2**63 for value in (self.definition_id or "1", *self.character_ids)
        ):
            raise ValueError("Invalid target.")
        return self


def _catalog(request):
    """Resolve the catalog administration service for this request."""
    return request.app.state.runtime.services.catalog_admin


@router.get("")
async def list_features(
    request: Request,
    response: Response,
    telegram_id: PlayerIdentity,
    filters: Annotated[FeatureFilters, Query()],
):
    """List feature definitions with a name search and category filter."""
    response.headers.update(PRIVATE)
    return await _catalog(request).list_features(
        telegram_id=telegram_id,
        query=filters.query,
        feature_type=filters.feature_type,
        offset=filters.offset,
    )


@router.get("/characters")
async def search_characters(request: Request, response: Response, telegram_id: PlayerIdentity, query: Search = ""):
    """Search eligible assignment targets by character name."""
    response.headers.update(PRIVATE)
    if not query.strip():
        raise HTTPException(422, "Введи имя персонажа.", headers=PRIVATE)
    return {"characters": await _catalog(request).search_feature_characters(telegram_id=telegram_id, query=query)}


@router.get("/{definition_id}")
async def get_feature(request: Request, response: Response, telegram_id: PlayerIdentity, definition_id: FeatureId):
    """Open a reusable feature and its current assignments."""
    response.headers.update(PRIVATE)
    return await _catalog(request).get_feature(telegram_id=telegram_id, definition_id=definition_id)


@router.post("")
async def save_feature(request: Request, response: Response, telegram_id: PlayerIdentity):
    """Create or revise the feature and its assignments."""
    response.headers.update(PRIVATE)
    patch = await read_json_model(
        request, FeaturePatch, maximum=512_000, invalid="Проверь поля особенности и назначения."
    )
    return await _catalog(request).save_feature(
        telegram_id=telegram_id,
        definition_id=int(patch.definition_id) if patch.definition_id else None,
        revision=patch.revision,
        fields=patch.model_dump(include={"name", "description", "feature_type"}),
        character_ids={int(identifier) for identifier in patch.character_ids},
    )


@router.delete("/{definition_id}", status_code=204)
async def delete_feature(
    request: Request,
    response: Response,
    telegram_id: PlayerIdentity,
    definition_id: FeatureId,
    revision: Revision,
):
    """Remove a feature from the catalog and retire its assignments."""
    response.headers.update(PRIVATE)
    await _catalog(request).delete_feature(telegram_id=telegram_id, definition_id=definition_id, revision=revision)
