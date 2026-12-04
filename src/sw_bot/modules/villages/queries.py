"""Allowlisted village projections; content lists never select dossier columns."""

# SQLAlchemy's SQL function namespace is generated dynamically.
# pylint: disable=not-callable

import sqlalchemy as sa

from sw_bot.application.character_access import protected_owner
from sw_bot.database import models as db

BUILDING_TYPE_ORDER = (
    "defensive",
    "operational",
    "industrial",
    "entertainment",
    "special",
    "farm",
    "mine",
    "other",
)


def building_type_order(column):
    """Return the SQL sort key used for village building categories."""
    return sa.case(
        {code: index for index, code in enumerate(BUILDING_TYPE_ORDER)}, value=column, else_=len(BUILDING_TYPE_ORDER)
    )


async def public_data(connection, village: dict, *, private=False) -> dict:
    """Collect village card counts and include administrative totals only when requested."""
    village_id = village["village_id"]
    data = {
        key: village[key]
        for key in (
            "village_id",
            "name",
            "full_name",
            "buildings_enabled",
        )
    }
    data["active_characters"] = (
        await connection.execute(
            sa.select(sa.func.count())
            .select_from(db.Character)
            .where(db.Character.village_id == village_id, db.Character.status == "active")
        )
    ).scalar_one()
    data["administrative"] = private
    if not private:
        return data
    data.update({key: village[key] for key in ("code", "status", "description", "leader_name", "budget_enabled")})
    data["building_counts"] = {}
    if village["buildings_enabled"]:
        counts = (
            await connection.execute(
                sa.select(db.BuildingType.code, sa.func.count().label("count"))
                .select_from(db.VillageBuilding)
                .join(db.BuildingType, db.BuildingType.building_type_id == db.VillageBuilding.building_type_id)
                .where(
                    db.VillageBuilding.village_id == village_id,
                    db.VillageBuilding.status == "active",
                )
                .group_by(db.BuildingType.code)
            )
        ).mappings()
        data["building_counts"] = {row["code"]: row["count"] for row in counts}
    for base, key, code in (("base_farms", "farm_count", "farm"), ("base_mines", "mine_count", "mine")):
        data[key] = (
            village[base] + data["building_counts"].get(code, 0)
            if village["buildings_enabled"] and village[base] is not None
            else None
        )
    data["shinobi_capacity"] = data["farm_count"] * 2 if data["farm_count"] is not None else None
    data["team_count"] = (
        await connection.execute(
            sa.select(sa.func.count())
            .select_from(db.Team)
            .where(db.Team.village_id == village_id, db.Team.status == "active")
        )
    ).scalar_one()
    data["mission_statistics"] = [
        dict(row)
        for row in (
            await connection.execute(
                sa.select(
                    db.VillageMissionStatistic.mission_rank,
                    db.VillageMissionStatistic.success_count,
                    db.VillageMissionStatistic.failure_count,
                )
                .where(db.VillageMissionStatistic.village_id == village_id)
                .order_by(db.VillageMissionStatistic.mission_rank)
            )
        ).mappings()
    ]
    return data


# pylint: disable-next=too-many-return-statements
def section_query(section: str, village_id: int, *, private: bool, building_type_id: int | None = None):
    """Build a village-scoped list statement with public or administrative field visibility."""
    literal = sa.literal
    if section == "shinobi":
        return (
            sa.select(
                literal("shinobi").label("kind"),
                db.Character.character_id.label("id"),
                db.Character.name,
                db.Rank.name.label("rank_name"),
                db.TelegramUser.telegram_id,
                db.TelegramUser.username,
                protected_owner(db.Character.user_id).label("protected_owner"),
            )
            .outerjoin(db.Rank, db.Rank.rank_id == db.Character.rank_id)
            .join(db.TelegramUser, db.TelegramUser.user_id == db.Character.user_id)
            .where(db.Character.village_id == village_id, db.Character.status == "active")
        )
    if section == "buildings":
        query = (
            sa.select(
                literal("building").label("kind"),
                db.VillageBuilding.village_building_id.label("id"),
                db.VillageBuilding.name,
                db.BuildingType.code.label("building_type_code"),
                db.BuildingType.name.label("building_type_name"),
            )
            .join(db.BuildingType, db.BuildingType.building_type_id == db.VillageBuilding.building_type_id)
            .where(db.VillageBuilding.village_id == village_id, db.VillageBuilding.status == "active")
        )
        if not private:
            query = query.where(db.BuildingType.code == "entertainment")
        return (
            query if building_type_id is None else query.where(db.VillageBuilding.building_type_id == building_type_id)
        )
    if section == "teams":
        return sa.select(literal("team").label("kind"), db.Team.team_id.label("id"), db.Team.name).where(
            db.Team.village_id == village_id, db.Team.status == "active"
        )
    if section == "organizations":
        query = sa.select(
            literal("organization").label("kind"),
            db.VillageDocument.village_document_id.label("id"),
            db.VillageDocument.title.label("name"),
        ).where(db.VillageDocument.village_id == village_id, db.VillageDocument.kind == "organization")
        return query if private else query.where(db.VillageDocument.is_private.is_(False))
    if section == "documents":
        query = sa.select(
            db.VillageDocument.kind.label("kind"),
            db.VillageDocument.village_document_id.label("id"),
            db.VillageDocument.title.label("name"),
        ).where(db.VillageDocument.village_id == village_id, db.VillageDocument.kind != "organization")
        return query if private else query.where(db.VillageDocument.is_private.is_(False))
    if section == "treasury":
        return sa.select(
            literal("budget_transaction").label("kind"),
            db.VillageBudgetTransaction.village_budget_transaction_id.label("id"),
            db.VillageBudgetTransaction.description.label("name"),
            db.VillageBudgetTransaction.amount_ryo,
            db.VillageBudgetTransaction.balance_before_ryo,
            db.VillageBudgetTransaction.balance_after_ryo,
            db.VillageBudgetTransaction.category,
            db.VillageBudgetTransaction.created_at,
        ).where(db.VillageBudgetTransaction.village_id == village_id)
    if section == "awareness":
        return (
            sa.select(
                literal("awareness").label("kind"),
                db.Village.village_id.label("id"),
                db.Village.name,
                db.Village.name.label("target_name"),
                db.VillageAwareness.value,
            )
            .select_from(db.VillageAwareness)
            .join(db.Village, db.Village.village_id == db.VillageAwareness.target_village_id)
            .where(db.VillageAwareness.source_village_id == village_id, db.Village.code != "suna")
        )
    if section == "map":
        query = (
            sa.select(
                sa.literal("building").label("kind"),
                db.VillageBuilding.village_building_id.label("id"),
                db.VillageBuilding.name,
                db.VillageBuilding.map_x,
                db.VillageBuilding.map_y,
                db.BuildingType.code.label("building_type_code"),
                db.VillageBuilding.status,
            )
            .join(db.BuildingType, db.BuildingType.building_type_id == db.VillageBuilding.building_type_id)
            .where(
                db.VillageBuilding.village_id == village_id,
                db.VillageBuilding.map_x.is_not(None),
                db.VillageBuilding.status != "archived",
            )
        )
        return (
            query
            if private
            else query.where(db.BuildingType.code == "entertainment", db.VillageBuilding.status == "active")
        )
    raise ValueError(f"Unknown village section: {section}")


def entry_query(section: str, village_id: int, entry_id: int, *, private: bool):
    """Select one record using the same scope and visibility rules as its section."""
    if section == "buildings":
        query = (
            sa.select(
                sa.literal("building").label("kind"),
                db.VillageBuilding.village_building_id.label("id"),
                db.VillageBuilding.name,
                db.VillageBuilding.description.label("body"),
                db.VillageBuilding.effect,
                db.VillageBuilding.map_x,
                db.VillageBuilding.map_y,
                db.BuildingType.code.label("building_type_code"),
                db.BuildingType.name.label("building_type_name"),
            )
            .join(db.BuildingType, db.BuildingType.building_type_id == db.VillageBuilding.building_type_id)
            .where(
                db.VillageBuilding.village_id == village_id,
                db.VillageBuilding.village_building_id == entry_id,
            )
        )
        return (
            query
            if private
            else query.where(db.BuildingType.code == "entertainment", db.VillageBuilding.status == "active")
        )
    if section == "teams":
        return sa.select(
            sa.literal("team").label("kind"),
            db.Team.team_id.label("id"),
            db.Team.name,
            db.Team.description.label("body"),
        ).where(db.Team.village_id == village_id, db.Team.team_id == entry_id, db.Team.status == "active")
    if section in {"documents", "organizations"}:
        query = sa.select(
            db.VillageDocument.kind.label("kind"),
            db.VillageDocument.village_document_id.label("id"),
            db.VillageDocument.title.label("name"),
            db.VillageDocument.body,
        ).where(db.VillageDocument.village_id == village_id, db.VillageDocument.village_document_id == entry_id)
        query = (
            query.where(db.VillageDocument.kind == "organization")
            if section == "organizations"
            else query.where(db.VillageDocument.kind != "organization")
        )
        return query if private else query.where(db.VillageDocument.is_private.is_(False))
    raise ValueError(f"Unknown village entry section: {section}")


def member_query(section: str, village_id: int, entry_id: int):
    """Select active, registered roster members in the village for a team or building."""
    model, entry_column = {
        "teams": (db.TeamMember, db.TeamMember.team_id),
        "buildings": (db.BuildingStaff, db.BuildingStaff.village_building_id),
        "organizations": (db.OrganizationMember, db.OrganizationMember.village_document_id),
    }[section]
    return (
        sa.select(db.Character.character_id, db.Character.name, model.role)
        .select_from(model)
        .join(db.Character, db.Character.character_id == model.character_id)
        .where(entry_column == entry_id, db.Character.village_id == village_id, db.Character.status == "active")
        .order_by(db.Character.name, db.Character.character_id)
    )


def building_types_query(village_id: int, *, private=True):
    """Select building categories that have at least one visible record in the village."""
    query = sa.select(db.BuildingType.building_type_id.label("id"), db.BuildingType.name, db.BuildingType.code).where(
        db.BuildingType.code != "complex",
        sa.exists().where(
            db.VillageBuilding.building_type_id == db.BuildingType.building_type_id,
            db.VillageBuilding.village_id == village_id,
            db.VillageBuilding.status == "active",
        ),
    )
    return query if private else query.where(db.BuildingType.code == "entertainment")
