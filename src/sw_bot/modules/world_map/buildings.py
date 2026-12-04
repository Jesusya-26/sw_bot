"""Authorize and store building markers separately from the public atlas release."""

import re
from functools import lru_cache

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.application.policies import require_village_admin
from sw_bot.database.models import AtlasBuildingPlacement, AtlasBuildingViewer, BuildingType, Character, Village
from sw_bot.database.models import VillageBuilding as Building
from sw_bot.modules.world_map.release import current_release, read_interior
from sw_bot.shared.errors.common import AccessDeniedError, EntityNotFoundById

CELL = re.compile(r"(?:0|-?[1-9][0-9]{0,5}),(?:0|-?[1-9][0-9]{0,5})")
LEGACY_ORIGIN = 5


def normalize_placement(value):
    """Keep the editor patch in the same canonical coordinate system as the atlas."""
    if value is None:
        return None
    if (
        not isinstance(value, dict)
        or set(value) != {"layer", "cell"}
        or value["layer"] not in ("world", "village")
        or not isinstance(value["cell"], str)
        or not CELL.fullmatch(value["cell"])
    ):
        raise ApplicationValidationError("Выберите клетку на карте.")
    return value


def _wire(placement, map_x=None, map_y=None):
    """Read existing positive village coordinates until the next atlas placement change."""
    if placement is not None:
        return {"layer": placement["layer"], "cell": f"{placement['q']},{placement['r']}"}
    if map_x is not None and map_y is not None:
        return {"layer": "village", "cell": f"{map_x - LEGACY_ORIGIN},{map_y - LEGACY_ORIGIN}"}
    return None


async def building_location(connection, building_id, *, map_x=None, map_y=None):
    """Read a canonical location in the caller's existing transaction."""
    row = (
        (
            await connection.execute(
                sa.select(AtlasBuildingPlacement).where(AtlasBuildingPlacement.building_id == building_id)
            )
        )
        .mappings()
        .one_or_none()
    )
    return _wire(row, map_x, map_y)


@lru_cache(maxsize=32)
def _interior_slots(code, digest):
    """Cache eligible village cells for a release digest and provide slots for legacy interiors."""
    if digest is None:
        return frozenset((q, r) for q in range(-2, 3) for r in range(-2, 3) if abs(q + r) <= 2 and (q, r) != (0, 0))
    return frozenset(
        (cell["q"], cell["r"])
        for cell in read_interior(code, digest)["cells"]
        if cell["surface"] == "land" and cell.get("building") in (None, "none")
    )


class AtlasCells:
    """Project country membership, playable cells and immutable village landmarks."""

    def __init__(self):
        """Index the current release by village code and axial world coordinates."""
        release = current_release()
        self.countries = {row["id"]: row["territoryId"] for row in release["world"]["villages"]}
        self.world = {f"{row['q']},{row['r']}": row["territoryId"] for row in release["world"]["cells"]}
        self.interiors = release["interiors"]

    def has_village_slot(self, code, q, r):
        """Check that a village coordinate is available for a player-managed building."""
        return (q, r) in _interior_slots(code, self.interiors.get(code))

    def territory(self, village, placement):
        """Resolve a world placement or a village interior to its owning country."""
        if placement["layer"] == "world":
            return self.world.get(placement["cell"])
        return self.countries.get(village["code"])

    def slot(self, village, placement):
        """Validate placement against the building's own country or village."""
        layer = placement["layer"]
        q, r = (int(value) for value in placement["cell"].split(","))
        if layer == "village" and not self.has_village_slot(village["code"], q, r):
            raise ApplicationValidationError("На этой клетке деревни нельзя разместить сооружение.")
        if layer == "world":
            country = self.territory(village, placement)
            if country is None or country != self.countries.get(village["code"]):
                raise ApplicationValidationError("Выберите клетку в границах страны этой деревни.")
        return layer, village["village_id"] if layer == "village" else 0, q, r


async def check_placement(connection, village, placement, *, building_id=None):
    """Check cell availability, including placements saved in old village data."""
    layer, area, q, r = AtlasCells().slot(village, placement)
    if layer == "village":
        position = sa.or_(
            sa.and_(
                AtlasBuildingPlacement.layer == layer,
                AtlasBuildingPlacement.area_id == area,
                AtlasBuildingPlacement.q == q,
                AtlasBuildingPlacement.r == r,
            ),
            sa.and_(
                AtlasBuildingPlacement.building_id.is_(None),
                Building.village_id == area,
                Building.map_x == q + LEGACY_ORIGIN,
                Building.map_y == r + LEGACY_ORIGIN,
            ),
        )
    else:
        position = sa.and_(
            AtlasBuildingPlacement.layer == layer,
            AtlasBuildingPlacement.area_id == area,
            AtlasBuildingPlacement.q == q,
            AtlasBuildingPlacement.r == r,
        )
    query = (
        sa.select(Building.village_building_id)
        .outerjoin(AtlasBuildingPlacement, AtlasBuildingPlacement.building_id == Building.village_building_id)
        .where(position)
    )
    if building_id is not None:
        query = query.where(Building.village_building_id != building_id)
    if (await connection.execute(query.limit(1))).scalar_one_or_none() is not None:
        raise ConflictError("Клетка уже занята сооружением.")
    return layer, area, q, r


async def write_placement(connection, village, building_id, placement):
    """Apply a validated location in the caller's transaction and prevent concurrent collisions."""
    command = None
    if placement is not None:
        layer, area, q, r = await check_placement(connection, village, placement, building_id=building_id)
        values = {"layer": layer, "area_id": area, "q": q, "r": r}
        command = (
            insert(AtlasBuildingPlacement)
            .values(building_id=building_id, **values)
            .on_conflict_do_nothing()
            .returning(AtlasBuildingPlacement.building_id)
        )
    await connection.execute(sa.delete(AtlasBuildingPlacement).where(AtlasBuildingPlacement.building_id == building_id))
    if command is not None and (await connection.execute(command)).scalar_one_or_none() is None:
        raise ConflictError("Клетка уже занята сооружением.")
    await connection.execute(
        sa.update(Building).where(Building.village_building_id == building_id).values(map_x=None, map_y=None)
    )


def _locations_query():
    """Build a stable building list joined to its village, type, and optional atlas placement."""
    return (
        sa.select(
            Building.village_building_id,
            Building.village_id,
            Building.name,
            Building.status,
            Building.map_x,
            Building.map_y,
            Village.code,
            BuildingType.code.label("type_code"),
            BuildingType.name.label("type_name"),
            AtlasBuildingPlacement.layer,
            AtlasBuildingPlacement.q,
            AtlasBuildingPlacement.r,
        )
        .join(Village, Village.village_id == Building.village_id)
        .join(BuildingType, BuildingType.building_type_id == Building.building_type_id)
        .outerjoin(AtlasBuildingPlacement, AtlasBuildingPlacement.building_id == Building.village_building_id)
        .order_by(Building.name, Building.village_building_id)
    )


def _item(row):
    """Serialize a building's identity and type for the atlas and placement picker."""
    return {
        "id": str(row["village_building_id"]),
        "name": row["name"],
        "typeCode": row["type_code"],
        "typeName": row["type_name"],
    }


def _location(row):
    """Read a canonical placement with a fallback to legacy village coordinates."""
    return _wire(row if row["layer"] else None, row["map_x"], row["map_y"])


def _can_manage(actor, village_id):
    """Check whether the actor can manage a building in the given village."""
    return actor.is_superadmin or village_id in actor.admin_village_ids


async def _villages(connection):
    """Load villages in display order with the fields needed for atlas access and placement."""
    return (
        (
            await connection.execute(
                sa.select(Village.village_id, Village.name, Village.code, Village.buildings_enabled).order_by(
                    Village.name, Village.village_id
                )
            )
        )
        .mappings()
        .all()
    )


async def _own_village(connection, actor):
    """Find the active character's village for player visibility checks."""
    return (
        await connection.execute(
            sa.select(Character.village_id)
            .where(Character.user_id == actor.user_id, Character.status == "active")
            .order_by(Character.character_id)
            .limit(1)
        )
    ).scalar_one_or_none()


async def _viewer_grants(connection, village_id):
    """Load the building IDs explicitly shared with the viewer's village."""
    if village_id is None:
        return set()
    return set(
        (
            await connection.execute(
                sa.select(AtlasBuildingViewer.building_id).where(AtlasBuildingViewer.village_id == village_id)
            )
        ).scalars()
    )


def _wire_village(row, atlas):
    """Serialize a village and its mapping to the atlas country."""
    return {
        "id": str(row["village_id"]),
        "name": row["name"],
        "code": row["code"],
        "territoryId": atlas.countries.get(row["code"]),
    }


def _marker(row, location, actor):
    """Serialize a positioned building with its owner village and edit permission."""
    return {
        **_item(row),
        **location,
        "villageId": str(row["village_id"]),
        "editable": bool(_can_manage(actor, row["village_id"])),
    }


def _map_location(atlas, row):
    """Discard missing, malformed, or obsolete placements for the current atlas release."""
    location = _location(row)
    if location is None or not CELL.fullmatch(location["cell"]):
        return None
    try:
        atlas.slot(row, location)
    except ApplicationValidationError:
        return None
    return location


class AtlasBuildings:
    """Read only visible building markers and manage locations in an authorized area."""

    def __init__(self, operations):
        """Retain the operation factory that supplies the actor and transaction for each atlas action."""
        self._operations = operations

    async def markers(self, *, telegram_id):
        """List visible buildings and the village interiors the viewer can open or manage.

        Anonymous viewers receive no building or village access metadata. Authenticated viewers see markers
        according to their village, explicit visibility, and management scope.
        """
        if telegram_id is None:
            return {
                "items": [],
                "canEditAll": False,
                "editableTerritories": [],
                "editableVillages": [],
                "visibleVillages": [],
            }
        async with self._operations.by_telegram_id(telegram_id) as operation:
            connection, actor = operation.connection, operation.actor
            atlas = AtlasCells()
            villages = await _villages(connection)
            by_id = {row["village_id"]: row for row in villages}
            own = await _own_village(connection, actor)
            own_country = atlas.countries.get(by_id[own]["code"]) if own in by_id else None
            granted = await _viewer_grants(connection, own)
            managed = [row for row in villages if _can_manage(actor, row["village_id"])]
            countries = {country for row in managed if (country := atlas.countries.get(row["code"]))}
            visible_plans = {own, *(row["village_id"] for row in managed)}
            items = []
            query = _locations_query().where(
                sa.or_(AtlasBuildingPlacement.layer.is_not(None), Building.map_x.is_not(None))
            )
            for row in (await connection.execute(query)).mappings():
                location = _map_location(atlas, row)
                if location is None:
                    continue
                territory = atlas.territory(row, location)
                staff_access = (
                    actor.is_superadmin or row["village_id"] in actor.admin_village_ids or territory in countries
                )
                player_access = (
                    not managed
                    and own is not None
                    and row["status"] == "active"
                    and (
                        row["village_building_id"] in granted
                        or (
                            row["type_code"] == "entertainment"
                            and (own == row["village_id"] or own_country is not None and own_country == territory)
                        )
                    )
                )
                if staff_access or player_access:
                    items.append(_marker(row, location, actor))
                    if location["layer"] == "village":
                        visible_plans.add(row["village_id"])
            return {
                "items": items,
                "canEditAll": actor.is_superadmin,
                "editableTerritories": sorted(countries),
                "editableVillages": [_wire_village(row, atlas) for row in managed],
                "visibleVillages": [
                    _wire_village(row, atlas) for row in villages if row["village_id"] in visible_plans
                ],
            }

    async def options(self, *, telegram_id, placement, village_id):
        """List placeable buildings for a cell or return the building already occupying it."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            connection, actor = operation.connection, operation.actor
            atlas = AtlasCells()
            villages = await _villages(connection)
            if placement["layer"] == "world":
                territory = atlas.world.get(placement["cell"])
                if territory is None:
                    raise ApplicationValidationError("Выберите клетку в границах страны.")
                area = [row for row in villages if atlas.countries.get(row["code"]) == territory]
            else:
                area = [row for row in villages if row["village_id"] == village_id]
            allowed = {row["village_id"] for row in area if _can_manage(actor, row["village_id"])}
            if not allowed and not (actor.is_superadmin and placement["layer"] == "world"):
                raise AccessDeniedError(village_id, "atlas_building")
            if placement["layer"] == "village":
                atlas.slot(area[0], placement)
            ids = {row["village_id"] for row in area}
            rows = (await connection.execute(_locations_query().where(Building.village_id.in_(ids)))).mappings()
            items = []
            occupant = None
            for row in rows:
                current = _location(row)
                managed = row["village_id"] in allowed
                if current == placement:
                    occupant = _marker(row, current, actor)
                elif current is None and managed and row["status"] != "archived":
                    items.append(_item(row))
            return {"items": items if occupant is None else [], "building": occupant}

    async def placement(self, *, telegram_id, building_id, location, expected=None):
        """Set or remove a building marker under its owner's village lock.

        Matching locations are idempotent. Removal can supply the expected current location so a stale map cannot
        remove a marker that has already moved.
        """
        async with self._operations.by_telegram_id(telegram_id) as operation:
            connection, actor = operation.connection, operation.actor
            village, building = await self._managed_building(connection, actor, building_id)
            current = await building_location(connection, building_id, map_x=building["map_x"], map_y=building["map_y"])
            if current == location:
                return
            if expected is not None and expected != current:
                raise ConflictError("Расположение изменилось. Обновите карту и повторите действие.")
            if location is not None and current is not None:
                raise ConflictError("Сооружение уже размещено. Сначала снимите текущую отметку.")
            if location is not None and building["status"] == "archived":
                raise ApplicationValidationError("Архивное сооружение нельзя разместить на карте.")
            await write_placement(connection, village, building_id, location)

    @staticmethod
    async def _managed_building(connection, actor, building_id, *, write=True):
        """Resolve the building, check village management rights, and lock rows in editor order."""
        village_id = (
            await connection.execute(sa.select(Building.village_id).where(Building.village_building_id == building_id))
        ).scalar_one_or_none()
        if village_id is None:
            raise EntityNotFoundById(building_id, "building")
        require_village_admin(actor, village_id)
        # Match the village editor's lock ordering to avoid a lost edit or deadlock.
        village = sa.select(Village).where(Village.village_id == village_id)
        building = sa.select(Building).where(Building.village_building_id == building_id)
        if write:
            village, building = village.with_for_update(), building.with_for_update()
        parent = (await connection.execute(village)).mappings().one_or_none()
        row = (await connection.execute(building)).mappings().one_or_none()
        if parent is None or row is None:
            raise EntityNotFoundById(building_id, "building")
        return parent, row

    async def visibility(self, *, telegram_id, building_id, village_ids=None):
        """Read or replace the villages explicitly granted visibility of the building."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            connection, actor = operation.connection, operation.actor
            await self._managed_building(connection, actor, building_id, write=village_ids is not None)
            villages = await _villages(connection)
            query = sa.select(AtlasBuildingViewer.village_id).where(AtlasBuildingViewer.building_id == building_id)
            existing = set((await connection.execute(query)).scalars())
            if village_ids is not None:
                if village_ids - {row["village_id"] for row in villages}:
                    raise ApplicationValidationError("Одна из выбранных деревень не найдена.")
                if old := existing - village_ids:
                    await connection.execute(
                        sa.delete(AtlasBuildingViewer).where(
                            AtlasBuildingViewer.building_id == building_id,
                            AtlasBuildingViewer.village_id.in_(old),
                        )
                    )
                if added := village_ids - existing:
                    await connection.execute(
                        sa.insert(AtlasBuildingViewer),
                        [{"building_id": building_id, "village_id": village_id} for village_id in sorted(added)],
                    )
                existing = village_ids
            return {
                "villages": [{"id": str(row["village_id"]), "name": row["name"]} for row in villages],
                "villageIds": [str(value) for value in sorted(existing)],
            }
