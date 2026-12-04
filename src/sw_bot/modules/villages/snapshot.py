"""Read the complete native village record without attachment or import provenance data."""

import sqlalchemy as sa

from sw_bot.application.character_access import visible_character
from sw_bot.database import models as db
from sw_bot.modules.villages.queries import public_data


def clean(row):
    """Keep business values and stable record identifiers, excluding storage details."""
    excluded = {
        "import_key",
        "import_digest",
        "imported_at",
        "creation_key",
        "is_complex",
        "parent_building_id",
        "administrative",
    }
    return {
        key: value
        for key, value in dict(row).items()
        if key not in excluded and (not key.startswith("source_") or key == "source_village_id")
    }


async def _rows(connection, model, predicate):
    """Return a village snapshot section ordered by its table's primary key."""
    query = sa.select(model).where(predicate).order_by(*model.__table__.primary_key.columns)
    return [clean(row) for row in (await connection.execute(query)).mappings()]


async def village_snapshot(connection, actor, village):
    """Include all records, including archived entries; never load a character dossier."""
    village_id = village["village_id"]
    summary = {**village, **await public_data(connection, village, private=True)}
    if not village["budget_enabled"] or village["budget_confirmed_at"] is None:
        summary["budget_ryo"] = None
    data = {"schema_version": 1, "village": clean(summary)}
    for key, model in (
        ("buildings", db.VillageBuilding),
        ("teams", db.Team),
        ("documents", db.VillageDocument),
        ("missions", db.Mission),
        ("mission_statistics", db.VillageMissionStatistic),
        ("budget_transactions", db.VillageBudgetTransaction),
    ):
        data[key] = await _rows(connection, model, model.village_id == village_id)
    data["organizations"] = [row for row in data["documents"] if row["kind"] == "organization"]
    data["documents"] = [row for row in data["documents"] if row["kind"] != "organization"]
    types = {row["building_type_id"]: row for row in (await connection.execute(sa.select(db.BuildingType))).mappings()}
    for row in data["buildings"]:
        definition = types.get(row["building_type_id"], {})
        row["building_type_name"] = definition.get("name")
        row["building_type_code"] = definition.get("code")
    await _attach_village_members(connection, data, village_id)
    visible = set(
        (await connection.execute(sa.select(db.Character.character_id).where(visible_character(actor)))).scalars()
    )
    data["shinobi"] = [
        (
            dict(row)
            if row["character_id"] in visible
            else {key: row[key] for key in ("character_id", "name", "rank_name")}
        )
        for row in (
            await connection.execute(
                sa.select(
                    db.Character.character_id, db.Character.name, db.Character.status, db.Rank.name.label("rank_name")
                )
                .outerjoin(db.Rank, db.Rank.rank_id == db.Character.rank_id)
                .where(db.Character.village_id == village_id)
                .order_by(db.Character.character_id)
            )
        ).mappings()
    ]
    targets = db.Village.__table__.alias("export_awareness_target")
    data["awareness"] = [
        clean(row)
        for row in (
            await connection.execute(
                sa.select(db.VillageAwareness, targets.c.name.label("target_name"))
                .join(targets, targets.c.village_id == db.VillageAwareness.target_village_id)
                .where(
                    db.VillageAwareness.source_village_id == village_id,
                    targets.c.code != "suna",
                    village["code"] != "suna",
                )
                .order_by(db.VillageAwareness.target_village_id)
            )
        ).mappings()
    ]
    participants = (
        (
            await connection.execute(
                sa.select(db.MissionParticipant, db.Character.name)
                .join(db.Character, db.Character.character_id == db.MissionParticipant.character_id)
                .where(db.MissionParticipant.mission_id.in_([row["mission_id"] for row in data["missions"]]))
                .order_by(db.MissionParticipant.character_id)
            )
        )
        .mappings()
        .all()
    )
    for mission in data["missions"]:
        mission["participants"] = [
            (
                clean(row)
                if row["character_id"] in visible
                else {key: row[key] for key in ("mission_id", "character_id", "name")}
            )
            for row in participants
            if row["mission_id"] == mission["mission_id"]
        ]
    return data


async def _attach_village_members(connection, data, village_id):
    """Load active local members for teams, organizations and operational buildings."""
    for key, model, field in (
        ("buildings", db.BuildingStaff, "village_building_id"),
        ("teams", db.TeamMember, "team_id"),
        ("organizations", db.OrganizationMember, "village_document_id"),
    ):
        identifiers = [row[field] for row in data[key]]
        members = (
            (
                await connection.execute(
                    sa.select(model, db.Character.name)
                    .join(db.Character, db.Character.character_id == model.character_id)
                    .where(
                        getattr(model, field).in_(identifiers),
                        db.Character.village_id == village_id,
                        db.Character.status == "active",
                    )
                    .order_by(db.Character.character_id)
                )
            )
            .mappings()
            .all()
        )
        for row in data[key]:
            if key != "buildings" or row.get("building_type_code") == "operational":
                row["members"] = [clean(member) for member in members if member[field] == row[field]]
