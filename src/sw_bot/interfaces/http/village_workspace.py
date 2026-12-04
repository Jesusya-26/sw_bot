"""Serve native village views with the same scope as the village service."""

# Route handlers carry typed path parameters alongside request and authentication dependencies.
# pylint: disable=too-many-arguments,too-many-positional-arguments

import asyncio
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel

from sw_bot.application.policies import require_village_admin
from sw_bot.interfaces.documents.styled_dossier import prepare_image
from sw_bot.interfaces.http.player_access import PlayerIdentity
from sw_bot.interfaces.http.web_http import PRIVATE, RecordId
from sw_bot.modules.villages.service import VillageViewMode
from sw_bot.modules.world_map.config import world_map_enabled
from sw_bot.shared.errors.common import AccessDeniedError, EntityNotFoundById

router = APIRouter(prefix="/app", include_in_schema=False)
Section = Literal[
    "shinobi", "buildings", "map", "documents", "teams", "organizations", "treasury", "missions", "awareness"
]
EntrySection = Literal["buildings", "documents", "teams", "organizations"]
View = Annotated[VillageViewMode | None, Query()]
SECTION_FIELDS = {
    "shinobi": ("rank_name", "profile_url", "can_open_dossier"),
    "buildings": ("building_type_code", "building_type_name"),
    "map": ("map_x", "map_y", "building_type_code", "status"),
    "treasury": ("amount_ryo", "balance_before_ryo", "balance_after_ryo", "category", "created_at"),
    "awareness": ("value",),
}


class VillageFilters(BaseModel):
    """Validate pagination and building search before constructing a query."""

    cursor: Annotated[int, Query(ge=0, le=2**31 - 1)] = 0
    q: Annotated[str, Query(max_length=100)] = ""
    category: Annotated[int | None, Query(gt=0, lt=2**63)] = None


Filters = Annotated[VillageFilters, Depends()]


def _services(request):
    """Resolve the application services for this request."""
    return request.app.state.runtime.services


async def _own(services, telegram_id):
    """Resolve the village from the active character."""
    village = await services.villages.get_my_village(telegram_id=telegram_id)
    if village is None:
        raise HTTPException(404, "У активного персонажа пока нет деревни.", headers=PRIVATE)
    return village.village_id


@router.get("/player/village/workspace")
async def player_village_workspace(
    request: Request, response: Response, telegram_id: PlayerIdentity, view: View = None
):
    """Return a public village summary and administrative facts only for local staff."""
    response.headers.update(PRIVATE)
    services = _services(request)
    village = await services.villages.get_my_village(telegram_id=telegram_id)
    if village is None:
        if view == "admin":
            raise HTTPException(404, "У активного персонажа пока нет деревни.", headers=PRIVATE)
        return {"village": None}
    actor = await services.identity.get_actor(telegram_id=telegram_id)
    can_admin = actor.is_superadmin or village.village_id in actor.admin_village_ids
    if view == "admin":
        require_village_admin(actor, village.village_id)
    admin = can_admin and view != "player"
    data = village.data
    details = {"id": str(village.village_id), "administrative": admin, "can_admin": can_admin}
    sections = ["shinobi", "documents", "map"]
    if data["buildings_enabled"]:
        sections.insert(1, "buildings")
    if admin:
        private = (
            await services.villages.get_admin_details(telegram_id=telegram_id, village_id=village.village_id)
        ).data
        details.update(
            {
                key: private[key]
                for key in (
                    "leader_name",
                    "description",
                    "team_count",
                    "shinobi_capacity",
                    "budget_ryo",
                    "budget_enabled",
                    "farm_count",
                    "mine_count",
                )
            }
        )
        sections.extend(["teams", "organizations", "missions"])
        if private["budget_enabled"]:
            sections.append("treasury")
        if private["code"] != "suna":
            sections.append("awareness")
    details.update({key: data[key] for key in ("name", "full_name", "active_characters")})
    atlas = "/app/map?from=player" if world_map_enabled() else None
    return {"village": details, "sections": sections, "world_map_url": atlas}


async def _page(services, telegram_id, village_id, section, filters, *, view):
    """Project the requested page using the village service's current visibility rules."""
    if section == "missions":
        if view == "player":
            raise AccessDeniedError(village_id, "village")
        village = await services.villages.get_admin_details(telegram_id=telegram_id, village_id=village_id)
        items = [
            {key: row[key] for key in ("mission_rank", "success_count", "failure_count")}
            for row in village.data["mission_statistics"]
        ]
        return {"items": items, "next_cursor": None}
    options = {"building_type_id": filters.category, "search": filters.q} if section == "buildings" else {}
    page = await services.villages.get_section(
        telegram_id=telegram_id,
        village_id=village_id,
        section=section,
        cursor=filters.cursor,
        limit=18,
        view=view,
        **options,
    )
    items = [
        {
            "id": str(item["id"]),
            "name": item["name"],
            "kind": item["kind"],
            **{field: item[field] for field in SECTION_FIELDS.get(section, ())},
        }
        for item in page["items"]
    ]
    result = {"items": items, "next_cursor": page["next_cursor"]}
    if section == "buildings" and filters.cursor == 0:
        types = await services.villages.get_building_types(
            telegram_id=telegram_id, village_id=village_id, limit=50, view=view
        )
        result["categories"] = [{"id": str(item["id"]), "name": item["name"]} for item in types["items"]]
    if section == "treasury":
        result["budget_ryo"] = page["budget_ryo"]
    return result


async def _gallery(attachments, telegram_id, building_id, entry_path, view):
    """List ready gallery images using authenticated paths to the same building and view."""
    cursor = 0
    items = []
    query = f"?view={view}" if view is not None else ""
    while cursor is not None:
        page = await attachments.list_for_target(
            telegram_id=telegram_id, target_kind="building", target_id=building_id, kind="image", cursor=cursor
        )
        items.extend(
            {
                "name": item.file_name,
                "main": item.is_main,
                "url": f"{entry_path}/images/{item.attachment_id}{query}",
            }
            for item in page.items
        )
        cursor = page.next_cursor
    return items


async def _entry(services, telegram_id, village_id, section, entry_id, *, view, entry_path, admin_route=False):
    """Return a visible record with administrative placement confined to staff view."""
    entry = {
        "telegram_id": telegram_id,
        "village_id": village_id,
        "section": section,
        "entry_id": entry_id,
        "view": view,
    }
    item = await services.villages.get_entry(**entry)
    fields = ("name", "body", "effect", "building_type_name", "map_x", "map_y")
    extra = {}
    if section == "buildings":
        fields += ("building_type_code", "village_name", "administrative", "can_admin")
        extra["images"] = await _gallery(services.attachments, telegram_id, entry_id, entry_path, view)
        item = await services.villages.get_entry(**entry)
        if admin_route and not item["can_admin"]:
            raise AccessDeniedError(village_id, "village")
        if item["administrative"]:
            extra["map_placement"] = await services.world_map.article_location(
                telegram_id=telegram_id, village_id=village_id, building_id=entry_id
            )
    return {
        **{key: item[key] for key in fields if key in item},
        **extra,
        "members": [{"name": member["name"], "role": member["role"]} for member in item.get("members", ())],
    }


def _require_building_image(attachment, building_id):
    """Reject ready files whose kind or owning building differs from the requested gallery."""
    if not attachment.is_image or (attachment.target_kind, attachment.target_id) != ("building", building_id):
        raise EntityNotFoundById(attachment.attachment_id, "attachment")


async def _building_image(services, telegram_id, village_id, entry_id, attachment_id, *, view, admin_route=False):
    """Check current building visibility and attachment ownership before serving normalized bytes."""
    entry = {
        "telegram_id": telegram_id,
        "village_id": village_id,
        "section": "buildings",
        "entry_id": entry_id,
        "view": view,
    }
    await services.villages.get_entry(**entry)
    gallery = services.attachments
    try:
        attachment = await gallery.get(telegram_id=telegram_id, attachment_id=attachment_id)
        _require_building_image(attachment, entry_id)
        download = await gallery.download(telegram_id=telegram_id, attachment_id=attachment_id)
    except (AccessDeniedError, EntityNotFoundById):
        # A guessed attachment ID must never reveal the building that actually owns it.
        raise EntityNotFoundById(attachment_id, "attachment") from None
    _require_building_image(download.attachment, entry_id)
    try:
        content = await asyncio.to_thread(prepare_image, download.content)
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError):
        raise EntityNotFoundById(attachment_id, "attachment") from None
    building = await services.villages.get_entry(**entry)
    if admin_route and not building["can_admin"]:
        raise AccessDeniedError(village_id, "village")
    media_type = "image/png" if content.startswith(b"\x89PNG\r\n\x1a\n") else "image/jpeg"
    return Response(content, media_type=media_type, headers=PRIVATE)


@router.get("/player/village/sections/{section}")
async def player_village_section(
    request: Request,
    response: Response,
    telegram_id: PlayerIdentity,
    section: Section,
    filters: Filters,
    view: View = None,
):
    """Read a visible section of the active character's village."""
    response.headers.update(PRIVATE)
    services = _services(request)
    return await _page(services, telegram_id, await _own(services, telegram_id), section, filters, view=view)


@router.get("/player/village/sections/{section}/{entry_id}")
async def player_village_entry(
    request: Request,
    response: Response,
    telegram_id: PlayerIdentity,
    section: EntrySection,
    entry_id: RecordId,
    view: View = None,
):
    """Read one visible document, building or roster entry in the active village."""
    response.headers.update(PRIVATE)
    services = _services(request)
    return await _entry(
        services,
        telegram_id,
        await _own(services, telegram_id),
        section,
        entry_id,
        view=view,
        entry_path=request.url.path,
    )


@router.get("/player/village/sections/buildings/{entry_id}/images/{attachment_id}")
async def player_building_image(
    request: Request, telegram_id: PlayerIdentity, entry_id: RecordId, attachment_id: RecordId, view: View = None
):
    """Serve one gallery image of a visible building in the active village."""
    services = _services(request)
    return await _building_image(
        services, telegram_id, await _own(services, telegram_id), entry_id, attachment_id, view=view
    )


@router.get("/admin/villages/{village_id}/buildings")
async def admin_buildings(
    request: Request,
    response: Response,
    telegram_id: PlayerIdentity,
    village_id: RecordId,
    filters: Filters,
    view: View = None,
):
    """Search the building directory of a village the actor administers."""
    response.headers.update(PRIVATE)
    services = _services(request)
    require_village_admin(await services.identity.get_actor(telegram_id=telegram_id), village_id)
    return await _page(services, telegram_id, village_id, "buildings", filters, view=view)


@router.get("/admin/villages/{village_id}/buildings/{entry_id}")
async def admin_building(
    request: Request,
    response: Response,
    telegram_id: PlayerIdentity,
    village_id: RecordId,
    entry_id: RecordId,
    view: View = None,
):
    """Read administrative building information after verifying village scope."""
    response.headers.update(PRIVATE)
    services = _services(request)
    require_village_admin(await services.identity.get_actor(telegram_id=telegram_id), village_id)
    return await _entry(
        services,
        telegram_id,
        village_id,
        "buildings",
        entry_id,
        view=view,
        entry_path=request.url.path,
        admin_route=True,
    )


@router.get("/admin/villages/{village_id}/buildings/{entry_id}/images/{attachment_id}")
async def admin_building_image(
    request: Request,
    telegram_id: PlayerIdentity,
    village_id: RecordId,
    entry_id: RecordId,
    attachment_id: RecordId,
    view: View = None,
):
    """Serve one gallery image in an administered village using the selected projection."""
    services = _services(request)
    require_village_admin(await services.identity.get_actor(telegram_id=telegram_id), village_id)
    return await _building_image(
        services, telegram_id, village_id, entry_id, attachment_id, view=view, admin_route=True
    )
