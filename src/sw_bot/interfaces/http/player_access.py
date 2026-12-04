"""Restrict the player workspace to current SHINOBIPASS members."""

from dataclasses import dataclass
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from sw_bot.application.errors import CharacterNotFoundError
from sw_bot.interfaces.http.web_assets import mini_app_page
from sw_bot.interfaces.http.web_http import PRIVATE
from sw_bot.interfaces.http.web_session import WebIdentity
from sw_bot.messages import text as copy_text
from sw_bot.modules.shinobipass.contracts import MembershipStatus
from sw_bot.modules.world_map.config import world_map_enabled

router = APIRouter(prefix="/app/player", include_in_schema=False)


@dataclass(frozen=True)
class PlayerAccess:
    """One verified Telegram identity and its freshly evaluated membership."""

    telegram_id: int
    status: MembershipStatus


async def require_player(request: Request, telegram_id: WebIdentity) -> PlayerAccess:
    """Treat the web session as identity only and authorize each cabinet request."""
    services = request.app.state.runtime.services
    status = await services.shinobipass.status(telegram_id=telegram_id)
    if not status.active:
        raise HTTPException(403, copy_text("shinobipass.required"), headers=PRIVATE)
    return PlayerAccess(telegram_id, status)


ActivePlayer = Annotated[PlayerAccess, Depends(require_player)]


def _player_identity(access: ActivePlayer) -> int:
    """Expose a Telegram ID only after the current subscription check."""
    return access.telegram_id


PlayerIdentity = Annotated[int, Depends(_player_identity)]
StatisticsCharacter = Annotated[int | None, Query(gt=0, lt=2**63)]
StatisticsKind = Literal["posts", "battles", "missions"]


@router.get("")
async def player_page():
    """Serve the cabinet shell, without personal data until session authorization."""
    return mini_app_page("player.html", model_viewer=True)


@router.get("/session")
async def player_session(access: ActivePlayer, response: Response):
    """Describe cabinet access and the available world map entry point."""
    response.headers.update(PRIVATE)
    return {**_membership_data(access.status), "world_map_url": "/app/map?from=player" if world_map_enabled() else None}


def _membership_data(status: MembershipStatus):
    """Return only the source and expiry of the active access term."""
    return {"source": status.source, "expires_at": status.expires_at.isoformat() if status.expires_at else None}


@router.get("/workspaces")
async def available_workspaces(request: Request, access: ActivePlayer, response: Response):
    """Describe which workspace the current pass holder can use."""
    response.headers.update(PRIVATE)
    services = request.app.state.runtime.services
    actor = await services.identity.get_actor(telegram_id=access.telegram_id)
    return {
        "admin": bool(actor.is_superadmin or actor.admin_village_ids or actor.is_questionnaire_reviewer),
        "player": True,
    }


@router.get("/account")
async def player_account(request: Request, access: ActivePlayer, response: Response):
    """Return the player's own account, current character, and access term."""
    response.headers.update(PRIVATE)
    services = request.app.state.runtime.services
    actor = await services.identity.get_actor(telegram_id=access.telegram_id)
    profile = await services.identity.get_player_profile(telegram_id=access.telegram_id)
    character = await services.character_queries.get_current(telegram_id=access.telegram_id)
    active = None
    if character:
        gallery = await services.attachments.list_for_target(
            telegram_id=access.telegram_id,
            target_kind="character",
            target_id=character.character_id,
            kind="image",
            limit=1,
        )
        village = (
            await services.villages.get_my_village(telegram_id=access.telegram_id) if character.village_id else None
        )
        active = {
            "name": character.name,
            "has_village": character.village_id is not None,
            "portrait_id": str(gallery.main_attachment_id) if gallery.main_attachment_id else None,
            "village_name": village.name if village else None,
        }
    roles = []
    if actor.is_superadmin:
        roles.append("superadmin")
    if actor.admin_village_ids:
        roles.append("village_admin")
    if actor.is_questionnaire_reviewer:
        roles.append("questionnaire_reviewer")
    return {
        "profile": profile,
        "roles": roles,
        "character": active,
        "membership": _membership_data(access.status),
    }


@router.get("/village")
async def player_village(
    request: Request, telegram_id: PlayerIdentity, response: Response, cursor: Annotated[int, Query(ge=0, lt=2**31)] = 0
):
    """Return the public overview and roster of the current character's village."""
    response.headers.update(PRIVATE)
    service = request.app.state.runtime.services.villages
    village = await service.get_my_village(telegram_id=telegram_id)
    if village is None:
        return {"village": None}
    roster = await service.get_section(
        telegram_id=telegram_id, village_id=village.village_id, section="shinobi", cursor=cursor, limit=12
    )
    return {
        "village": {
            "name": village.name,
            "full_name": village.data["full_name"],
            "active_characters": village.data["active_characters"],
        },
        "roster": [{"name": item["name"], "rank": item["rank_name"]} for item in roster["items"]],
        "next_cursor": roster["next_cursor"],
    }


@router.get("/account/statistics")
async def player_statistics(
    request: Request, response: Response, telegram_id: PlayerIdentity, character_id: StatisticsCharacter = None
):
    """Return personal counters and the characters available in the profile selector."""
    response.headers.update(PRIVATE)
    queries = request.app.state.runtime.services.character_queries
    try:
        data = await queries.get_player_statistics(telegram_id=telegram_id, character_id=character_id)
    except CharacterNotFoundError as error:
        raise HTTPException(404, "Персонаж не найден.", headers=PRIVATE) from error
    for character in data["characters"]:
        character["character_id"] = str(character["character_id"])
    return data


@router.get("/account/statistics/{kind}")
async def player_statistics_history(  # pylint: disable=too-many-arguments
    request: Request,
    response: Response,
    telegram_id: PlayerIdentity,
    kind: StatisticsKind,
    *,
    character_id: StatisticsCharacter = None,
    offset: Annotated[int, Query(ge=0, lt=2**31)] = 0,
):
    """Return a page of private linked entries for the selected activity category."""
    response.headers.update(PRIVATE)
    queries = request.app.state.runtime.services.character_queries
    try:
        return await queries.get_player_statistics_history(
            telegram_id=telegram_id, kind=kind, character_id=character_id, offset=offset
        )
    except CharacterNotFoundError as error:
        raise HTTPException(404, "Персонаж не найден.", headers=PRIVATE) from error
