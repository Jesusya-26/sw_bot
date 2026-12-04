"""Project passive worn-item modifiers without mutating a character's stored stats."""

from decimal import Decimal

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.database import models as db
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.equipment_stats import validate_equipped_stat_modifiers


async def _template_definitions(connection, items):
    """Fetch only missing ancestors; a variant inherits its nearest explicit map."""
    definitions = {item["item_template_id"]: item for item in items}
    pending = {
        item["base_template_id"] for item in items if item.get("base_template_id") is not None
    } - definitions.keys()
    while pending:
        rows = (
            (
                await connection.execute(
                    sa.select(
                        db.ItemTemplate.item_template_id,
                        db.ItemTemplate.base_template_id,
                        db.ItemTemplate.equipped_stat_modifiers,
                    ).where(db.ItemTemplate.item_template_id.in_(pending))
                )
            )
            .mappings()
            .all()
        )
        definitions.update({row["item_template_id"]: row for row in rows})
        pending = {row["base_template_id"] for row in rows if row["base_template_id"] is not None} - definitions.keys()
    return definitions


def _modifiers(template_id, definitions):
    """Do not add a base bonus twice or inherit through an explicit empty override."""
    seen = set()
    while template_id is not None:
        if template_id in seen:
            raise ApplicationValidationError(copy_text("characters.equipment_stats._modifiers.text_01"))
        seen.add(template_id)
        definition = definitions.get(template_id)
        if definition is None:
            raise ApplicationValidationError(copy_text("characters.equipment_stats._modifiers.text_02"))
        modifiers = definition.get("equipped_stat_modifiers")
        if modifiers is not None:
            try:
                return validate_equipped_stat_modifiers(modifiers)
            except ValueError as exc:
                raise ApplicationValidationError(str(exc)) from exc
        template_id = definition.get("base_template_id")
    return {}


async def project_equipped_stats(connection, stats, items, *, character_id):
    """Add each worn unit to the temporary component, preserving unknown raw values."""
    worn = [
        item
        for item in items
        if item.get("location") == "equipped" and item.get("parent_item_id") is None and item.get("retired_at") is None
    ]
    sources = _equipment_sources(worn, await _template_definitions(connection, worn))
    stat_types = {
        row["code"]: row
        for row in (
            await connection.execute(sa.select(db.StatType).order_by(db.StatType.sort_order, db.StatType.stat_type_id))
        ).mappings()
    }
    if sources.keys() - stat_types.keys():
        raise ApplicationValidationError(copy_text("characters.equipment_stats.project_equipped_stats.text_01"))
    projected = {row["code"]: dict(row) for row in stats}
    for code in sources.keys() - projected.keys():
        definition = stat_types[code]
        projected[code] = {
            "character_id": character_id,
            "stat_type_id": definition["stat_type_id"],
            "name": definition["name"],
            "code": code,
            "kind": definition["kind"],
            "base_value": None,
            "bonus_value": None,
            "temporary_value": None,
        }
    for code, stat in projected.items():
        stored = stat["temporary_value"]
        equipment_sources = sources.get(code, [])
        equipment = sum((row["value"] for row in equipment_sources), Decimal(0))
        stat.update(
            stored_temporary_value=stored,
            equipment_temporary_value=equipment,
            equipment_sources=equipment_sources,
            temporary_value=stored + equipment if stored is not None else None,
        )
        values = (stat["base_value"], stat["bonus_value"], stat["temporary_value"])
        stat["total_value"] = sum(values) if all(value is not None for value in values) else None
    return sorted(projected.values(), key=lambda stat: (stat_types[stat["code"]]["sort_order"], stat["stat_type_id"]))


def _equipment_sources(worn, definitions):
    """Record each worn item that contributes a nonzero modifier."""
    sources = {}
    for item in worn:
        for code, amount in _modifiers(item["item_template_id"], definitions).items():
            if amount:
                sources.setdefault(code, []).append(
                    {
                        "inventory_item_id": item["inventory_item_id"],
                        "item_template_id": item["item_template_id"],
                        "name": item["name"],
                        "value": Decimal(amount) * item["quantity"],
                    }
                )
    return sources


async def load_worn_items(connection, character_id):
    """Read only the fields needed for equipment stat bonuses in inventory order."""
    item, template = db.InventoryItem, db.ItemTemplate
    rows = await connection.execute(
        sa.select(
            item.inventory_item_id,
            item.item_template_id,
            item.quantity,
            item.location,
            template.name,
            template.base_template_id,
            template.equipped_stat_modifiers,
        )
        .join(template, template.item_template_id == item.item_template_id)
        .where(
            item.character_id == character_id,
            item.location == "equipped",
            item.parent_item_id.is_(None),
            item.retired_at.is_(None),
        )
        .order_by(item.inventory_item_id)
    )
    return rows.mappings().all()
