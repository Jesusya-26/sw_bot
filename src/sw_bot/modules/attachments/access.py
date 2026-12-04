"""Resolve attachment targets through the same current ownership and village scope as cards."""

from dataclasses import dataclass

import sqlalchemy as sa

from sw_bot.application.character_access import require_character_access
from sw_bot.application.errors import ApplicationValidationError, CharacterNotFoundError
from sw_bot.application.policies import require_village_admin
from sw_bot.database import models as db
from sw_bot.messages import text as copy_text
from sw_bot.modules.missions.access import load_mission, require_visibility
from sw_bot.shared.errors.common import AccessDeniedError, EntityNotFoundById


@dataclass(frozen=True)
class TargetAccess:
    """Describe a visible target, including its current village and the actor's write permission."""

    name: str
    can_manage: bool
    village_id: int | None


def target_predicate(target_kind, target_id):
    """Build an attachment filter for a validated target kind and positive identifier."""
    if (
        target_kind not in {"character", "building", "mission"}
        or not isinstance(target_id, int)
        or isinstance(target_id, bool)
        or target_id < 1
    ):
        raise ApplicationValidationError(copy_text("attachments.access.target_predicate.text_01"))
    column = {
        "character": db.Attachment.character_id,
        "building": db.Attachment.village_building_id,
        "mission": db.Attachment.mission_id,
    }[target_kind]
    return column == target_id


def row_target(row):
    """Extract the owning entity from an attachment's mutually exclusive target fields."""
    if row["character_id"] is not None:
        return "character", row["character_id"]
    if row.get("mission_id") is not None:
        return "mission", row["mission_id"]
    return "building", row["village_building_id"]


async def require_target(operation, target_kind, target_id, *, write=False, lock=False):
    """Read target state on every operation; mutation locks serialize gallery quotas and main selection."""
    target_predicate(target_kind, target_id)
    if target_kind == "mission":
        mission = await load_mission(operation.connection, target_id, lock=lock)
        await require_visibility(operation.connection, operation.actor, mission)
        if write:
            require_village_admin(operation.actor, mission["village_id"])
        admin = operation.actor.is_superadmin or mission["village_id"] in operation.actor.admin_village_ids
        return TargetAccess(mission["title"], admin, mission["village_id"])
    if target_kind == "character":
        query = sa.select(db.Character).where(db.Character.character_id == target_id)
        row = (await operation.connection.execute(query.with_for_update() if lock else query)).mappings().one_or_none()
        if row is None:
            raise CharacterNotFoundError(target_id)
        await require_character_access(operation.connection, operation.actor, row)
        return TargetAccess(row["name"], True, row["village_id"])

    # Village policy flags belong to the aggregate and are locked before building mutations.
    village_id = (
        await operation.connection.execute(
            sa.select(db.VillageBuilding.village_id).where(db.VillageBuilding.village_building_id == target_id)
        )
    ).scalar_one_or_none()
    if village_id is None:
        raise EntityNotFoundById(target_id, "building")
    village_query = sa.select(db.Village).where(db.Village.village_id == village_id)
    village = (
        (await operation.connection.execute(village_query.with_for_update() if lock else village_query))
        .mappings()
        .one()
    )
    query = sa.select(db.VillageBuilding).where(db.VillageBuilding.village_building_id == target_id)
    row = (await operation.connection.execute(query.with_for_update() if lock else query)).mappings().one_or_none()
    if row is None or row["village_id"] != village_id:
        raise AccessDeniedError(target_id, "building")
    admin = operation.actor.is_superadmin or village_id in operation.actor.admin_village_ids
    if not village["buildings_enabled"] or (write and not admin):
        raise AccessDeniedError(target_id, "building")
    if not admin:
        building_type = (
            await operation.connection.execute(
                sa.select(db.BuildingType.code).where(db.BuildingType.building_type_id == row["building_type_id"])
            )
        ).scalar_one_or_none()
        if building_type != "entertainment":
            raise AccessDeniedError(target_id, "building")
        member = (
            await operation.connection.execute(
                sa.select(db.Character.character_id).where(
                    db.Character.user_id == operation.actor.user_id,
                    db.Character.village_id == village_id,
                    db.Character.status == "active",
                )
            )
        ).first()
        if member is None or row["status"] != "active":
            raise AccessDeniedError(target_id, "building")
    return TargetAccess(row["name"], admin, village_id)
