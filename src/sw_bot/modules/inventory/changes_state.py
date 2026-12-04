"""Canonical inventory snapshots shared by forms, proposals, and approval."""

import hashlib
import json
from copy import deepcopy
from datetime import date, datetime
from decimal import Decimal

import sqlalchemy as sa

from sw_bot.database import models as m
from sw_bot.modules.characters.inventory_view import load_inventory


def json_value(value):
    """Keep decimal quantities and timestamps stable across database drivers."""
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: json_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [json_value(item) for item in value]
    return value


def state_token(value):
    """Bind a change to the complete accepted graph and its catalog definitions."""
    encoded = json.dumps(json_value(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


async def rows(connection, model, *where):
    """Return plain row dictionaries in primary-key order for stable snapshots."""
    statement = sa.select(model.__table__).where(*where).order_by(*model.__table__.primary_key.columns)
    return [dict(row) for row in (await connection.execute(statement)).mappings()]


async def read_template(connection, template_id):
    """Return one canonical catalog definition, or None if it no longer exists."""
    return (await _read_templates(connection, (template_id,))).get(template_id)


async def _read_templates(connection, template_ids):
    """Load definitions and their optional profiles in a fixed number of queries."""
    if not template_ids:
        return {}
    definitions = await rows(connection, m.ItemTemplate, m.ItemTemplate.item_template_id.in_(template_ids))
    entries = {row["item_template_id"]: row for row in definitions}
    if not entries:
        return entries
    for name, model in (("container_profile", m.ContainerProfile), ("component_profile", m.PuppetComponentProfile)):
        profiles = await rows(connection, model, model.item_template_id.in_(entries))
        by_template = {row["item_template_id"]: row for row in profiles}
        for template_id, entry in entries.items():
            entry[name] = by_template.get(template_id)
    return entries


def with_template(item, template):
    """Replace all definition fields while retaining concrete instance facts."""
    result = deepcopy(item)
    for column in m.ItemTemplate.__table__.columns:
        if column.name != "item_template_id":
            result[column.name] = template[column.name]
    result["item_template_id"] = template["item_template_id"]
    result["catalog_name"] = template["name"]
    result["container_profile"] = deepcopy(template["container_profile"])
    result["component_profile"] = deepcopy(template["component_profile"])
    return result


async def _read_relationships(connection, item_ids):
    """Read current containment and installation records for active inventory."""
    relations = {}
    targets = (
        ("contained_characters", m.ContainedCharacter, "container_item_id", "released_at"),
        ("sealed_items", m.SealedItem, "item_id", "released_at"),
        ("mount_installations", m.ItemMountInstallation, "component_item_id", "removed_at"),
        ("puppet_installations", m.PuppetInstallation, "component_item_id", "removed_at"),
        ("puppets", m.PuppetAssembly, "inventory_item_id", None),
        ("chakra_cores", m.PuppetChakraCore, "inventory_item_id", None),
        ("remains", m.CharacterRemains, "inventory_item_id", "retired_at"),
    )
    for name, model, field, lifecycle in targets:
        where = [getattr(model, field).in_(item_ids)]
        if lifecycle:
            where.append(getattr(model, lifecycle).is_(None))
        relations[name] = await rows(connection, model, *where) if item_ids else []
    return relations


async def read_state(connection, character_id, *, include_retired=False):
    """Read active relationships as well as the human-facing canonical items."""
    items = await load_inventory(connection, character_id, include_retired=include_retired)
    relations = await _read_relationships(
        connection, tuple(item["inventory_item_id"] for item in items if item.get("retired_at") is None)
    )
    templates = await _read_templates(connection, sorted({item["item_template_id"] for item in items}))
    items = [with_template(item, templates[item["item_template_id"]]) for item in items]
    active = [item for item in items if item.get("retired_at") is None]
    # Usage is a derived presentation annotation and may include retired receipts
    # when a reviewer asks for historical names. It is never accepted state.
    token = state_token(
        {
            "items": [{key: value for key, value in item.items() if key != "usage"} for item in active],
            "relationships": relations,
        }
    )
    return {"items": items, "relationships": relations, "templates": templates, "state_token": token}


async def projected_state(context, character_id):
    """Share one initial token and one ordered mutable graph for each character."""
    key = ("inventory", character_id)
    if key not in context.projected:
        if (
            context.lock
            and context.connection.dialect.name == "postgresql"
            and "inventory_lock" not in context.projected
        ):
            # Catalog writers acquire this lock before the structural write mutex.
            await context.connection.execute(sa.text("SELECT pg_advisory_xact_lock(7369210400281)"))
            await context.connection.execute(sa.text("SELECT singleton_id FROM inventory.integrity_state FOR UPDATE"))
            context.projected["inventory_lock"] = True
        state = await read_state(context.connection, character_id)
        state["items"] = {item["inventory_item_id"]: item for item in state["items"]}
        state["next_id"] = -1
        context.projected[key] = state
    return context.projected[key]
