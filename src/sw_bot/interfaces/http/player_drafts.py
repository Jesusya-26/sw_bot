"""Read, store and discard the signed-in player's profile draft."""

from typing import Annotated, Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from sw_bot.interfaces.http.player_access import PlayerIdentity
from sw_bot.interfaces.http.player_requests import CharacterId, PlayerCommand
from sw_bot.interfaces.http.web_http import PRIVATE, read_json_model
from sw_bot.modules.characters.profile_links import MAX_ORIGIN_POSTS

router = APIRouter(prefix="/app/player/profile/draft", include_in_schema=False)
Revision = Annotated[int, Field(ge=0, lt=2**63)]
DraftField = Literal["name", "age", "height_cm", "weight_kg", "questionnaire_url", "origin_post_urls"]
DraftValue = (
    Annotated[str, StringConstraints(max_length=2048)]
    | int
    | float
    | Annotated[list[Annotated[str, StringConstraints(max_length=1024)]], Field(max_length=MAX_ORIGIN_POSTS)]
    | None
)


class DraftCommand(PlayerCommand):
    """Store bounded edit values before the player is ready to validate a submission."""

    model_config = ConfigDict(allow_inf_nan=False)
    id: CharacterId | None = None
    revision: Revision | None = None
    profile_version: Annotated[int, Field(ge=1, lt=2**63)]
    changes: Annotated[dict[DraftField, DraftValue], Field(min_length=1)]

    @model_validator(mode="after")
    def check_revision(self):
        """Validate the version pair together before comparing it to the stored revision."""
        if (self.id is None) != (self.revision is None):
            raise ValueError("Нужно указать номер и версию сохранённого черновика.")
        return self


class DiscardCommand(BaseModel):
    """Name the exact saved version that was sent or discarded."""

    model_config = ConfigDict(extra="forbid", strict=True)
    id: CharacterId
    revision: Revision


@router.get("")
async def get_draft(request: Request, response: Response, telegram_id: PlayerIdentity):
    """Return the current version without changing it."""
    draft = await request.app.state.runtime.services.player_drafts.get(telegram_id=telegram_id)
    response.headers.update(PRIVATE)
    return {"draft": draft}


@router.put("")
async def save_draft(request: Request, response: Response, telegram_id: PlayerIdentity):
    """Keep editable values isolated from the dossier and moderation queue."""
    command = await read_json_model(request, DraftCommand, maximum=48_000, invalid="Проверь поля черновика.")
    draft = await request.app.state.runtime.services.player_drafts.save(
        telegram_id=telegram_id,
        draft=command.model_dump(mode="json", exclude={"id", "revision"}),
        expected=(command.id, command.revision) if command.id else None,
    )
    response.headers.update(PRIVATE)
    return {"draft": draft}


@router.delete("", status_code=204)
async def discard_draft(request: Request, telegram_id: PlayerIdentity):
    """Discard only the caller's matching saved version."""
    command = await read_json_model(request, DiscardCommand, maximum=1000, invalid="Неверная версия черновика.")
    await request.app.state.runtime.services.player_drafts.discard(
        telegram_id=telegram_id, expected=(command.id, command.revision)
    )
    return Response(status_code=204, headers=PRIVATE)
