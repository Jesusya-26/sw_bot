"""Read typed source aliases only while their imported catalog snapshot is current."""

from collections.abc import Mapping

import sqlalchemy as sa

from sw_bot.database import models as db
from sw_bot.modules.catalogs.admin_storage import fingerprint, json_value
from sw_bot.modules.characters.hidden_mechanics import public_definition

MODELS = {"clan": db.Clan, "element": db.Element}
SOURCE_KINDS = {"clan": {"clan", "affiliation"}, "element": {"element"}}


def _source_entry(payload, code):
    """Find the source evidence associated with one recorded lineage origin."""
    if not isinstance(payload, Mapping) or payload.get("effect_policy") != "descriptive_only":
        return None
    entries = payload.get("entries")
    if not isinstance(entries, list):
        return None
    matches = [entry for entry in entries if isinstance(entry, Mapping) and entry.get("code") == code]
    return matches[0] if len(matches) == 1 else None


def _has_alias(candidate, reference):
    """Check whether a normalized name occurs among a lineage entry's reviewed aliases."""
    aliases = candidate.get("aliases") or []
    values = [candidate.get("name"), *(aliases if isinstance(aliases, list) else [])]
    return any(isinstance(value, str) and value.strip().casefold() == reference for value in values)


def _snapshot(model, row):
    """Extract the retained source values used when resolving older names."""
    return {
        "fields": json_value(
            {
                column.name: row[column.name]
                for column in model.__table__.columns
                if not column.primary_key and column.name not in {"created_at", "updated_at", "hidden_mechanics"}
            }
        )
    }


async def lookup_lineage_aliases(connection, kind: str, reference: str) -> list[dict]:
    """Preserve ambiguous aliases and reject bindings made stale by catalog edits."""
    if kind not in MODELS:
        return []
    model = MODELS[kind]
    key = next(iter(model.__table__.primary_key.columns))
    origin_table = db.LineageCatalogOrigin
    origins = (
        (await connection.execute(sa.select(origin_table).where(getattr(origin_table, key.name).is_not(None))))
        .mappings()
        .all()
    )
    if not origins:
        return []
    source_ids = {origin["source_document_id"] for origin in origins}
    sources = {
        row["source_document_id"]: row["payload"]
        for row in (
            await connection.execute(
                sa.select(db.CatalogSourceDocument.source_document_id, db.CatalogSourceDocument.payload).where(
                    db.CatalogSourceDocument.source_document_id.in_(source_ids)
                )
            )
        ).mappings()
    }
    matching = []
    wanted = reference.strip().casefold()
    for origin in origins:
        candidate = _source_entry(sources.get(origin["source_document_id"]), origin["code"])
        if candidate is None or candidate.get("kind") not in SOURCE_KINDS[kind] or not _has_alias(candidate, wanted):
            continue
        if fingerprint(candidate) == origin["candidate_sha256"]:
            matching.append(origin)
    if not matching:
        return []
    identifiers = {origin[key.name] for origin in matching}
    rows = (await connection.execute(sa.select(model).where(key.in_(identifiers)).order_by(key))).mappings()
    return [
        dict(row)
        for row in rows
        if any(
            origin[key.name] == row[key.name]
            and {"fields": public_definition(origin["target_snapshot"]["fields"])} == _snapshot(model, row)
            for origin in matching
        )
    ]
