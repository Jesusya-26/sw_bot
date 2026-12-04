"""Publish the world atlas and keep village detail in the subscribed workspace."""

from sqlalchemy import select

from sw_bot.application.errors import BlockedActorError, UnknownActorError
from sw_bot.application.operations import OperationFactory
from sw_bot.database.models.shinobi import Character
from sw_bot.database.models.villages import Village, VillageBuilding
from sw_bot.modules.shinobipass.access import active_membership
from sw_bot.modules.world_map.buildings import AtlasBuildings, AtlasCells, building_location
from sw_bot.modules.world_map.release import current_release, read_interior
from sw_bot.shared.errors.common import AccessDeniedError


class WorldMapService:
    """Provide public geometry and resolve any private village entry per request."""

    def __init__(self, operations: OperationFactory):
        """Bind reads to trusted actors and the process transaction manager."""
        self._operations = operations
        self.buildings = AtlasBuildings(operations)

    async def article_location(self, *, telegram_id, village_id, building_id):
        """Return the location of a building already authorized by the village article."""
        model = VillageBuilding
        async with self._operations.by_telegram_id(telegram_id) as operation:
            row = (
                (
                    await operation.connection.execute(
                        select(Village.code, model.map_x, model.map_y)
                        .join(Village, Village.village_id == model.village_id)
                        .where(model.village_building_id == building_id, model.village_id == village_id)
                    )
                )
                .mappings()
                .one_or_none()
            )
            if row is None:
                return None
            placement = await building_location(
                operation.connection, building_id, map_x=row["map_x"], map_y=row["map_y"]
            )
            return {**placement, "territoryId": AtlasCells().territory(row, placement)} if placement else None

    async def world(self, *, telegram_id: int | None = None) -> dict:
        """Return the public world and an optional authorized village entry."""
        release = current_release()
        village = await self._village_code(telegram_id) if telegram_id is not None else None
        village_id = village if village in release["interiors"] else None
        return {**release["world"], "revision": release["revision"], "myVillageId": village_id}

    async def my_village(self, *, telegram_id: int) -> dict | None:
        """Return the interior keyed by the current character's village code."""
        village = await self._village_code(telegram_id)
        return self._interior(village)

    async def village_plan(self, *, telegram_id: int, village_id: int) -> dict | None:
        """Return a selected village plan to its resident or current administrator."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            actor = operation.actor
            query = select(Village.code).where(Village.village_id == village_id)
            village = (await operation.connection.execute(query)).scalar_one_or_none()
            if village is None:
                raise AccessDeniedError(village_id, "village")
            if actor.is_superadmin or village_id in actor.admin_village_ids:
                return self._interior(village)
            resident = (
                await operation.connection.execute(
                    select(Character.character_id)
                    .where(
                        Character.village_id == village_id,
                        Character.user_id == actor.user_id,
                        Character.status == "active",
                        active_membership(Character.user_id),
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
            if resident is not None:
                return self._interior(village)
        plan = self._interior(village)
        if plan is not None:
            markers = await self.buildings.markers(telegram_id=telegram_id)
            if any(row["id"] == str(village_id) for row in markers["visibleVillages"]):
                return plan
        raise AccessDeniedError(village_id, "village")

    @staticmethod
    def _interior(village: str | None) -> dict | None:
        """Read published geometry from the current release."""
        if village is None:
            return None
        release = current_release()
        digest = release["interiors"].get(village)
        if digest is None:
            return None
        interior = read_interior(village, digest)
        return {**interior, "revision": release["revision"]}

    async def _village_code(self, telegram_id: int) -> str | None:
        """Resolve the current character's village with a live membership check."""
        try:
            async with self._operations.by_telegram_id(telegram_id) as operation:
                connection, actor = operation.connection, operation.actor
                result = await connection.execute(
                    select(Village.code)
                    .join(Character, Village.village_id == Character.village_id)
                    .where(
                        Character.user_id == actor.user_id,
                        Character.status == "active",
                        active_membership(Character.user_id),
                    )
                )
                return result.scalar_one_or_none()
        except (UnknownActorError, BlockedActorError):
            return None
