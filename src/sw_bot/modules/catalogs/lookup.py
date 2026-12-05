"""Find available catalog definitions by canonical names and import aliases."""

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from sw_bot.database.models import (
    Character,
    Clan,
    CombatTechnique,
    CombatTechniqueImport,
    Element,
    ItemTemplate,
    Rank,
    ShinobiClass,
    SocialTechnique,
    StatType,
    Village,
)
from sw_bot.modules.catalogs.authors import author_name
from sw_bot.modules.catalogs.class_rules import lookup_classes
from sw_bot.modules.catalogs.deletion import CATALOG_KINDS, catalog_entry_available
from sw_bot.modules.catalogs.element_controls import control_reference_name, eligible_control_stats
from sw_bot.modules.catalogs.import_contract import name_key
from sw_bot.modules.catalogs.import_storage import lookup_aliases
from sw_bot.modules.catalogs.item_names import name_tokens
from sw_bot.modules.catalogs.lineage_aliases import lookup_lineage_aliases
from sw_bot.modules.characters.hidden_mechanics import public_definition
from sw_bot.modules.workflow.access import WorkflowRow

CATALOGS = {
    "author": (Character, "character_id"),
    "village": (Village, "village_id"),
    "rank": (Rank, "rank_id"),
    "clan": (Clan, "clan_id"),
    "class": (ShinobiClass, "class_id"),
    "element": (Element, "element_id"),
    "stat": (StatType, "stat_type_id"),
    "chakra_control": (StatType, "stat_type_id"),
    "combat": (CombatTechnique, "combat_technique_id"),
    "social": (SocialTechnique, "social_technique_id"),
    "item": (ItemTemplate, "item_template_id"),
}


async def lookup(connection: AsyncConnection, kind: str, reference: str | None) -> list[WorkflowRow]:
    """Find case-insensitive names without creating catalog records."""
    if kind not in CATALOGS or not isinstance(reference, str):
        return []
    if kind == "author":
        reference = author_name(reference)
    if kind in {"class", "chakra_control"}:
        return await (lookup_classes if kind == "class" else _lookup_control)(connection, reference)
    if kind == "stat":
        normalized = control_reference_name(reference)
        exact = (
            (
                await connection.execute(
                    sa.select(StatType)
                    .where(
                        sa.or_(sa.func.lower(StatType.name) == normalized.lower(), StatType.code == reference),
                        catalog_entry_available("element", StatType.element_id),
                    )
                    .order_by(StatType.stat_type_id)
                )
            )
            .mappings()
            .all()
        )
        if exact:
            return [dict(row) for row in exact]
        ids = [
            row["element_id"]
            for row in await lookup(connection, "element", normalized.removesuffix("_control"))
            if row.get("has_chakra_control", True) and not row.get("is_dojutsu") and row.get("code") != "sakon_ukon"
        ]
        if ids:
            return [
                dict(row)
                for row in (
                    await connection.execute(
                        sa.select(StatType).where(StatType.element_id.in_(ids)).order_by(StatType.stat_type_id)
                    )
                ).mappings()
            ]
    _, key = CATALOGS[kind]
    rows, reordered = await _named_catalog_rows(connection, kind, reference)
    if kind in {"clan", "element"}:
        aliases = await lookup_lineage_aliases(connection, kind, reference)
        matches = {row[key]: public_definition(row) for row in [*rows, *aliases]}
        return await _available_matches(connection, kind, matches.values())
    result = [dict(row) for row in rows] if rows else await lookup_aliases(connection, kind, reference)
    if not result and reordered:
        result = [dict(row) for row in reordered]
    if not result and kind == "combat":
        aliases = (
            await connection.execute(
                sa.select(CombatTechnique, CombatTechniqueImport.snapshot.label("import_snapshot")).join(
                    CombatTechniqueImport
                )
            )
        ).mappings()
        result = list(
            {
                row["combat_technique_id"]: {key: value for key, value in row.items() if key != "import_snapshot"}
                for row in aliases
                if name_key(reference) in row["import_snapshot"].get("alias_keys", [])
            }.values()
        )
    return await _available_matches(connection, kind, result)


async def _available_matches(connection, kind, rows):
    """Keep active candidates and apply the catalog's availability rules before resolving a match."""
    rows = [row for row in rows if kind == "author" or row.get("is_active", True)]
    if kind not in CATALOG_KINDS or not rows:
        return rows
    model, key = CATALOGS[kind]
    column = getattr(model, key)
    available = set(
        (
            await connection.execute(
                sa.select(column).where(column.in_([row[key] for row in rows]), catalog_entry_available(kind, column))
            )
        ).scalars()
    )
    return [row for row in rows if row[key] in available]


async def _named_catalog_rows(connection, kind, reference):
    """Separate canonical names from item names that differ only by token order."""
    model, key = CATALOGS[kind]
    wanted = name_key(reference)
    conditions = [sa.func.lower(model.name) == reference.strip().lower()]
    if hasattr(model, "code"):
        conditions.append(sa.func.lower(model.code) == reference.strip().lower())
    active = model.is_active.is_(True) if kind != "author" and hasattr(model, "is_active") else sa.true()
    active = sa.and_(active, catalog_entry_available(kind, getattr(model, key)))
    rows = (
        (await connection.execute(sa.select(model.__table__).where(sa.or_(*conditions), active).limit(50)))
        .mappings()
        .all()
    )
    if rows:
        return rows, []
    # Apply the same Unicode normalization used by imported reference names.
    rows = (await connection.execute(sa.select(model.__table__).where(active).limit(10000))).mappings().all()
    normalized = [row for row in rows if name_key(row["name"]) == wanted or name_key(row.get("code") or "") == wanted]
    item_words = name_tokens(reference) if kind == "item" else ()
    reordered = [row for row in rows if name_tokens(row["name"]) == item_words] if item_words and not normalized else []
    return normalized, reordered


async def _lookup_control(connection: AsyncConnection, reference: str) -> list[WorkflowRow]:
    """Match only an explicit eligible control name or its canonical code."""
    wanted = control_reference_name(reference).casefold()
    return [
        row
        for row in await eligible_control_stats(connection)
        if wanted in {row["name"].casefold(), row["code"].casefold()}
    ]
