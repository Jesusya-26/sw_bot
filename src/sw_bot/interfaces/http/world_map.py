"""Serve the public atlas and the private village plan."""

from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from sw_bot.application.errors import BlockedActorError, UnknownActorError
from sw_bot.interfaces.http.web_assets import mini_app_page
from sw_bot.interfaces.http.web_http import PRIVATE, RecordId, read_json_model
from sw_bot.interfaces.http.web_session import OptionalWebIdentity, WebIdentity
from sw_bot.modules.world_map.buildings import CELL, normalize_placement
from sw_bot.modules.world_map.config import world_map_3d_enabled, world_map_enabled
from sw_bot.shared.errors.common import AccessDeniedError


class _MapRoute(APIRoute):
    """Apply the rollout switch and private cache policy to atlas responses."""

    def get_route_handler(self):
        """Reject disabled routes and keep authentication errors private too."""
        route = super().get_route_handler()

        async def handle(request: Request):
            """Keep feature gating and access failures consistent across the atlas routes."""
            if not world_map_enabled():
                return JSONResponse(
                    {"detail": "Карта сейчас недоступна. Вернись в бот и попробуй открыть её позже."},
                    status_code=404,
                    headers=PRIVATE,
                )
            try:
                response = await route(request)
            except (AccessDeniedError, BlockedActorError) as error:
                raise HTTPException(
                    403, "Этот раздел карты тебе недоступен. Вернись к карте мира.", headers=PRIVATE
                ) from error
            except UnknownActorError as error:
                raise HTTPException(401, "Открой карту из бота в Telegram.", headers=PRIVATE) from error
            except HTTPException as error:
                error.headers = {**(error.headers or {}), **PRIVATE}
                raise
            response.headers.update(PRIVATE)
            return response

        return handle


router = APIRouter(prefix="/app/map", include_in_schema=False, route_class=_MapRoute)


@router.get("")
async def map_page():
    """Serve the public atlas shell."""
    return mini_app_page("world-map.html")


@router.get("/world")
async def map_world(request: Request, telegram_id: OptionalWebIdentity):
    """Serve the world to any caller, adding village entry for authorized players."""
    data = await request.app.state.runtime.services.world_map.world(telegram_id=telegram_id)
    return {**data, "enable3d": world_map_3d_enabled()}


@router.get("/my-village")
async def map_my_village(request: Request, telegram_id: WebIdentity):
    """Serve only the interior of the caller's current village."""
    data = await request.app.state.runtime.services.world_map.my_village(telegram_id=telegram_id)
    if data is None:
        raise HTTPException(
            403, "Для карты деревни нужны активный персонаж из деревни и SHINOBIPASS. Пока доступна карта мира."
        )
    return data


@router.get("/villages/{village_id:int}")
async def map_village(request: Request, telegram_id: WebIdentity, village_id: RecordId):
    """Serve a selected plan with the same access checks as the village workspace."""
    plan = await request.app.state.runtime.services.world_map.village_plan(
        telegram_id=telegram_id, village_id=village_id
    )
    if plan is None:
        raise HTTPException(404, "План деревни пока не опубликован. Вернись к карте мира.")
    return plan


Layer = Literal["world", "village"]
Cell = Annotated[str, StringConstraints(pattern="^" + CELL.pattern + "$")]
VillageNumber = Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{0,18}$")]


class Location(BaseModel):
    """Bind the cell to one of the two supported atlas layers."""

    model_config = ConfigDict(extra="forbid", strict=True)
    layer: Layer
    cell: Cell


class PlacementChange(BaseModel):
    """Set or clear a building's atlas location."""

    model_config = ConfigDict(extra="forbid", strict=True)
    layer: Layer | None
    cell: Cell | None
    expected: Location | None = None

    @model_validator(mode="after")
    def check_scope(self):
        """Require a full location when placing a marker and no location when clearing it."""
        if (self.layer is None) != (self.cell is None):
            raise ValueError("Укажите клетку и слой карты.")
        return self


class VisibilityChange(BaseModel):
    """Replace the list of villages allowed to see a marker."""

    model_config = ConfigDict(extra="forbid", strict=True)
    villageIds: Annotated[list[VillageNumber], Field(max_length=100)]


def _buildings(request):
    """Resolve the building marker service from the application runtime."""
    return request.app.state.runtime.services.world_map.buildings


@router.get("/buildings")
async def map_buildings(request: Request, telegram_id: OptionalWebIdentity):
    """Serve the signed viewer's filtered markers independently of the world terrain."""
    return await _buildings(request).markers(telegram_id=telegram_id)


@router.get("/buildings/options")
async def placement_options(
    request: Request,
    telegram_id: WebIdentity,
    layer: Layer,
    cell: Annotated[str, Query(max_length=16)],
    village_id: Annotated[int | None, Query(gt=0, lt=2**63)] = None,
):
    """List unplaced buildings an administrator can use on the selected cell."""
    placement = normalize_placement({"layer": layer, "cell": cell})
    return await _buildings(request).options(telegram_id=telegram_id, placement=placement, village_id=village_id)


@router.put("/buildings/{building_id}/placement")
async def change_placement(request: Request, telegram_id: WebIdentity, building_id: RecordId):
    """Apply a placement command to the existing building."""
    command = await read_json_model(request, PlacementChange, maximum=4096, invalid="Выберите клетку на карте.")
    location = {"layer": command.layer, "cell": command.cell} if command.layer else None
    await _buildings(request).placement(
        telegram_id=telegram_id,
        building_id=building_id,
        location=location,
        expected=command.expected.model_dump() if command.expected else None,
    )
    return Response(status_code=204)


@router.get("/buildings/{building_id}/visibility")
async def building_visibility(request: Request, telegram_id: WebIdentity, building_id: RecordId):
    """List current grants and available recipient villages for an administrator."""
    return await _buildings(request).visibility(telegram_id=telegram_id, building_id=building_id)


@router.put("/buildings/{building_id}/visibility")
async def change_building_visibility(request: Request, telegram_id: WebIdentity, building_id: RecordId):
    """Replace the explicitly granted set of villages."""
    command = await read_json_model(request, VisibilityChange, maximum=4096, invalid="Выберите деревни из списка.")
    village_ids = {int(value) for value in command.villageIds}
    if any(value >= 2**63 for value in village_ids):
        raise HTTPException(422, "Выберите деревни из списка.")
    return await _buildings(request).visibility(
        telegram_id=telegram_id, building_id=building_id, village_ids=village_ids
    )
