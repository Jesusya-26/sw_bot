"""Read live catalog definitions and persist immutable import provenance on one connection."""

from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from sw_bot.database import models as db
from sw_bot.modules.catalogs.equipment_stats import (
    validate_equipped_stat_modifiers,
    validate_equipped_stat_references,
)
from sw_bot.modules.catalogs.import_contract import digest, name_key

CATALOG_MODELS = {"item_template": db.ItemTemplate, "social_technique": db.SocialTechnique}


async def lookup_aliases(connection: AsyncConnection, kind: str, reference: str) -> list[dict]:
    """Resolve reviewed source aliases to current catalog rows without creating records."""
    catalog_kind = {"item": "item_template", "social": "social_technique"}.get(kind)
    if catalog_kind is None:
        return []
    origins = (
        await connection.execute(
            sa.select(db.CatalogEntryOrigin.__table__).where(db.CatalogEntryOrigin.kind == catalog_kind)
        )
    ).mappings()
    identifiers = {
        row["item_template_id"] or row["social_technique_id"]
        for row in origins
        if name_key(reference)
        in {name_key(alias) for alias in (row["candidate"]["name"], *row["candidate"].get("aliases", []))}
    }
    if not identifiers:
        return []
    model = CATALOG_MODELS[catalog_kind]
    key = next(iter(model.__table__.primary_key.columns))
    return [
        dict(row)
        for row in (await connection.execute(sa.select(model.__table__).where(key.in_(identifiers)))).mappings()
    ]


def json_values(value):
    """Convert exact three-decimal catalog measurements into comparable JSON numbers."""
    if isinstance(value, Decimal):
        return int(value) if value == int(value) else float(value)
    if isinstance(value, dict):
        return {key: json_values(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_values(item) for item in value]
    return value


# pylint: disable-next=too-many-locals
async def read_state(connection: AsyncConnection) -> dict:
    """Read catalogs, profiles and source bindings from the caller's transaction snapshot."""
    state = {"origins": {}, "targets": {}}
    sources = {
        row["source_document_id"]: row["source_sha256"]
        for row in (await connection.execute(sa.select(db.CatalogSourceDocument.__table__))).mappings()
    }
    profiles = {}
    for model in (db.ContainerProfile, db.PuppetComponentProfile):
        rows = (await connection.execute(sa.select(model.__table__))).mappings()
        profiles[model.__tablename__] = {row["item_template_id"]: dict(row) for row in rows}
    for kind, model in CATALOG_MODELS.items():
        key = next(iter(model.__table__.primary_key.columns)).name
        targets = {}
        for row in (await connection.execute(sa.select(model.__table__))).mappings():
            identifier = row[key]
            snapshot = {"fields": {k: v for k, v in row.items() if k not in {key, "created_at"}}}
            for field, table in (
                ("container_profile", "container_profiles"),
                ("puppet_component_profile", "puppet_component_profiles"),
            ):
                profile = profiles[table].get(identifier) if kind == "item_template" else None
                snapshot[field] = {k: v for k, v in profile.items() if k != "item_template_id"} if profile else None
            targets[identifier] = {
                "id": identifier,
                "name": row["name"],
                "code": row.get("code"),
                "snapshot": json_values(snapshot),
                "aliases": [],
            }
        state["targets"][kind] = targets
    for row in (await connection.execute(sa.select(db.CatalogEntryOrigin.__table__))).mappings():
        origin = dict(row)
        origin["source_sha256"] = sources[row["source_document_id"]]
        state["origins"][row["code"]] = origin
        target = state["targets"][row["kind"]].get(row["item_template_id"] or row["social_technique_id"])
        if target:
            target["aliases"].extend((row["candidate"]["name"], *row["candidate"].get("aliases", [])))
    return state


async def insert_target(connection: AsyncConnection, entry: dict) -> int:
    """Create a catalog row only; profiles follow after every reference has a target."""
    model = CATALOG_MODELS[entry["kind"]]
    values = dict(entry["fields"], name=entry["name"])
    if entry["kind"] == "item_template":
        if "equipped_stat_modifiers" in values:
            values["equipped_stat_modifiers"] = validate_equipped_stat_modifiers(values["equipped_stat_modifiers"])
            await validate_equipped_stat_references(connection, values["equipped_stat_modifiers"])
        values["code"] = entry["code"]
    key = next(iter(model.__table__.primary_key.columns))
    return (await connection.execute(sa.insert(model).values(**values).returning(key))).scalar_one()


# pylint: disable-next=too-many-arguments,too-many-positional-arguments
async def store_origin(
    connection: AsyncConnection, entry: dict, source: dict, target_id: int, snapshot: dict, resolution: dict
) -> None:
    """Persist complete evidence and the observed target without modifying reused definitions."""
    source_hash = digest(source)
    source_id = (
        await connection.execute(
            sa.select(db.CatalogSourceDocument.source_document_id).where(
                db.CatalogSourceDocument.source_sha256 == source_hash
            )
        )
    ).scalar_one_or_none()
    if source_id is None:
        source_id = (
            await connection.execute(
                sa.insert(db.CatalogSourceDocument)
                .values(source_sha256=source_hash, payload=source)
                .returning(db.CatalogSourceDocument.source_document_id)
            )
        ).scalar_one()
    await connection.execute(
        sa.insert(db.CatalogEntryOrigin).values(
            code=entry["code"],
            kind=entry["kind"],
            source_document_id=source_id,
            item_template_id=target_id if entry["kind"] == "item_template" else None,
            social_technique_id=target_id if entry["kind"] == "social_technique" else None,
            candidate_sha256=digest(entry),
            candidate=entry,
            target_snapshot=snapshot,
            resolution=resolution,
        )
    )
