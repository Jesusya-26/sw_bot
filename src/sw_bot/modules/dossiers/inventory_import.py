"""Materialize reviewed v2 equipment and its typed relationships atomically."""

from __future__ import annotations

import re
from collections.abc import Mapping
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from sqlalchemy.exc import DBAPIError

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.database import models as m
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.authors import is_self_author
from sw_bot.modules.inventory.authorship import snapshot_authorship
from sw_bot.modules.inventory.equipment import equipment_database_error
from sw_bot.modules.inventory.rules import modification_properties
from sw_bot.modules.workflow.storage import add

if TYPE_CHECKING:
    from .approval import ImportContext

MAX_CONCRETE_ITEMS = 10_000


async def materialize_inventory(context: ImportContext, snapshot: Mapping[str, Any]) -> None:
    """Create instances in parent order, including receipts and mount history.

    The caller owns the decision transaction. Deferred PostgreSQL guards check
    the final graph, so a failed relationship rolls back the whole dossier.
    """
    inventory = snapshot["inventory"]
    plan = _plan_items(context, inventory)
    parent_indices = {item["key"]: index for index, item in enumerate(inventory)}
    puppet_modules = {}
    for puppet in snapshot.get("puppets", ()):
        puppet_id = await add(
            context.connection,
            m.DossierPuppet,
            character_id=context.character_id,
            name=puppet["name"],
            description="",
        )
        puppet_modules.update(dict.fromkeys(puppet["module_keys"], puppet_id))

    item_ids: dict[str, int] = {}
    while plan:
        ready = [entry for entry in plan if not entry[1]["parent_key"] or entry[1]["parent_key"] in item_ids]
        if not ready:
            raise ApplicationValidationError(copy_text("dossiers.approval._import_inventory.text_01"))
        for index, item, template_id, quantities in ready:
            parent_id = item_ids.get(item["parent_key"])
            for quantity in quantities:
                item_id = await add(
                    context.connection,
                    m.InventoryItem,
                    character_id=context.character_id,
                    item_template_id=template_id,
                    parent_item_id=parent_id,
                    placement_kind=item["placement_kind"] if parent_id is not None else "stored",
                    compartment_index=item["compartment_index"],
                    location=None if parent_id is not None else item["location"],
                    equipment_slot=item["equipment_slot"],
                    quantity=quantity,
                    condition=item["condition"],
                    durability=item["durability"],
                    source_request_id=context.request_id,
                )
                item_ids[item["key"]] = item_id
                if puppet_id := puppet_modules.get(item["key"]):
                    await context.connection.execute(
                        sa.insert(m.DossierPuppetModule).values(
                            inventory_item_id=item_id, character_id=context.character_id, puppet_id=puppet_id
                        )
                    )
                await _capabilities(context, item, item_id, index)
                await _modifications(context, snapshot, item, item_id, index)
                await _placement(context, parent_indices, item, item_id, parent_id)
                await _filling(context, snapshot, item, item_id, index)
            plan.remove((index, item, template_id, quantities))


def _plan_items(context: ImportContext, inventory: list[dict[str, Any]]) -> list[tuple]:
    """Bound concrete expansion before writing any part of the equipment graph."""
    children = {item["parent_key"] for item in inventory if item["parent_key"]}
    plan = []
    total = 0
    for index, item in enumerate(inventory):
        template_id = context.references[f"inventory.{index}.name"]
        quantities = _quantities(item, has_children=item["key"] in children)
        total += len(quantities)
        if total > MAX_CONCRETE_ITEMS:
            raise ApplicationValidationError(copy_text("dossiers.inventory_import._plan_items.text_01"))
        plan.append((index, item, template_id, quantities))
    return plan


def _quantities(item: Mapping[str, Any], *, has_children: bool) -> list[Decimal]:
    """Split modified leaf groups without duplicating occupied containers."""
    quantity = Decimal(item["quantity"])
    concrete = has_children or bool(item.get("mount_host"))
    if concrete and quantity != 1:
        raise ApplicationValidationError(copy_text("dossiers.inventory_import._quantities.text_01"))
    split = any(item.get(key) for key in ("modifications", "sealing_profile", "sealed_technique"))
    if not split or quantity == 1:
        return [quantity]
    if quantity != quantity.to_integral_value() or quantity > MAX_CONCRETE_ITEMS:
        raise ApplicationValidationError(copy_text("dossiers.inventory_import._quantities.text_02"))
    return [Decimal(1)] * int(quantity)


async def _capabilities(context: ImportContext, item: Mapping[str, Any], item_id: int, index: int) -> None:
    """Translate reviewed local keys into foreign keys of accepted entities."""
    host = item["mount_host"]
    if host:
        await add(
            context.connection, m.ItemMountHost, inventory_item_id=item_id, source_request_id=context.request_id, **host
        )
    profile = item["sealing_profile"]
    if not profile:
        return
    feature_id = context.feature_ids.get(profile["source_feature_key"])
    if feature_id is None or profile["allowed_character"] != "self":
        raise ApplicationValidationError(copy_text("dossiers.inventory_import._capabilities.text_01"))
    values = {
        key: value
        for key, value in profile.items()
        if key not in {"source_feature_key", "allowed_character", "sealing_technique"}
    }
    await add(
        context.connection,
        m.InstanceSealingProfile,
        inventory_item_id=item_id,
        source_feature_id=feature_id,
        allowed_character_id=context.character_id,
        source_request_id=context.request_id,
        sealing_technique_id=context.references.get(f"inventory.{index}.sealing_profile.sealing_technique"),
        **values,
    )


def _author(context: ImportContext, snapshot: Mapping[str, Any], path: str, name: str | None) -> int | None:
    """Resolve an existing author or the character being created in this import."""
    author_id = context.references.get(path)
    self_paths = getattr(context, "self_author_paths", None)
    if path in (self_paths or ()) or (
        self_paths is None and author_id is None and is_self_author(name, snapshot["profile"]["name"])
    ):
        return context.character_id
    return author_id


async def _modifications(
    context: ImportContext, snapshot: Mapping[str, Any], item: Mapping[str, Any], item_id: int, index: int
) -> None:
    """Preserve descriptive modifications on every concrete expanded instance."""
    for modification_index, modification in enumerate(item["modifications"]):
        author_id = _author(
            context, snapshot, f"inventory.{index}.modifications.{modification_index}.author", modification["author"]
        )
        properties = modification_facts(modification, item)
        attribution = await modification_attribution(context, snapshot, modification, properties, author_id)
        await add(
            context.connection,
            m.ItemModification,
            inventory_item_id=item_id,
            **attribution,
            author_label=modification["author"],
            source_request_id=context.request_id,
            **{
                key: value
                for key, value in modification.items()
                if key not in {"author", "properties", "author_ninjutsu", "technique_owner_ninjutsu"}
            },
            properties=properties,
        )


async def modification_attribution(context, snapshot, modification, properties, author_id) -> dict:
    """Capture reviewed creator and explicitly named technique-owner evidence."""
    author_id, author_ninjutsu = await snapshot_authorship(
        context.connection,
        character_id=author_id,
        label=modification.get("author"),
        ninjutsu=modification.get("author_ninjutsu"),
    )
    owner_label = properties.get("technique_owner_label")
    owner_id = context.character_id if is_self_author(owner_label, snapshot["profile"]["name"]) else None
    owner_id, owner_ninjutsu = await snapshot_authorship(
        context.connection,
        character_id=owner_id,
        label=owner_label,
        ninjutsu=modification.get("technique_owner_ninjutsu"),
    )
    return {
        "author_character_id": author_id,
        "author_ninjutsu": author_ninjutsu,
        "technique_owner_character_id": owner_id,
        "technique_owner_ninjutsu": owner_ninjutsu,
    }


async def _placement(
    context: ImportContext,
    parent_indices: Mapping[str, int],
    item: Mapping[str, Any],
    item_id: int,
    parent_id: int | None,
) -> None:
    """Keep the placement edge and its durable receipt in the same transaction."""
    if parent_id is None:
        return
    if item["placement_kind"] == "mounted":
        await add(
            context.connection,
            m.ItemMountInstallation,
            host_item_id=parent_id,
            component_item_id=item_id,
            source_request_id=context.request_id,
        )
    elif item["placement_kind"] == "sealed":
        parent_index = parent_indices[item["parent_key"]]
        operation_id = context.references.get(f"inventory.{parent_index}.sealing_profile.sealing_technique")
        await add(
            context.connection,
            m.SealedItem,
            item_id=item_id,
            container_item_id=parent_id,
            actor_character_id=context.character_id,
            sealing_technique_id=operation_id,
            source_request_id=context.request_id,
        )


async def _filling(
    context: ImportContext, snapshot: Mapping[str, Any], item: Mapping[str, Any], item_id: int, index: int
) -> None:
    """Record prepared cargo without changing the owner's learned techniques."""
    filling = item["sealed_technique"]
    if not filling:
        return
    path = f"inventory.{index}.sealed_technique"
    feature_key = filling.get("source_feature_key")
    feature_id = context.feature_ids.get(feature_key)
    if feature_key is not None and feature_id is None:
        raise ApplicationValidationError(copy_text("dossiers.inventory_import._filling.text_01"))
    sealed_by_id = _author(context, snapshot, f"{path}.sealed_by", filling["sealed_by"])
    if (item.get("sealing_profile") is not None or feature_key is not None) and sealed_by_id != context.character_id:
        raise ApplicationValidationError(copy_text("dossiers.inventory_import._filling.text_02", path=path))
    sealed_by_id, sealed_by_ninjutsu = await snapshot_authorship(
        context.connection,
        character_id=sealed_by_id,
        label=filling["sealed_by"],
        ninjutsu=filling.get("sealed_by_ninjutsu"),
    )
    owner_label = _technique_owner_label(item.get("description"))
    owner_id = context.character_id if is_self_author(owner_label, snapshot["profile"]["name"]) else None
    owner_id, owner_ninjutsu = await snapshot_authorship(
        context.connection,
        character_id=owner_id,
        label=owner_label,
        ninjutsu=filling.get("technique_owner_ninjutsu"),
    )
    await add(
        context.connection,
        m.SealedTechnique,
        container_item_id=item_id,
        technique_id=context.references[f"{path}.technique"],
        sealed_by_character_id=sealed_by_id,
        sealed_by_ninjutsu=sealed_by_ninjutsu,
        technique_owner_character_id=owner_id,
        technique_owner_ninjutsu=owner_ninjutsu,
        sealed_by_label=filling["sealed_by"],
        technique_owner_label=owner_label,
        sealing_technique_id=context.references.get(f"{path}.sealing_technique"),
        source_feature_id=feature_id,
        is_artisan_prepared=filling.get("is_artisan_prepared") is True,
        source_request_id=context.request_id,
    )


def _technique_owner_label(description: str | None) -> str | None:
    """Retain explicit source attribution without accepting item definition prose."""
    owner = re.search(r"(?im)^\s*Владелец\s+(?:запечатанной\s+)?техники\s*:\s*([^\r\n]+)", description or "")
    return owner.group(1).strip() if owner else None


def modification_facts(modification: Mapping[str, Any], item: Mapping[str, Any]) -> dict:
    """Preserve explicit technique attribution independently from source item prose."""
    properties = modification_properties(modification["modification_type"], modification.get("properties"))
    if modification["modification_type"] not in {"seal", "craft"} or properties.get("technique_owner_label"):
        return properties
    notes = properties.get("source_notes")
    owner = _technique_owner_label("\n".join(str(note) for note in notes) if isinstance(notes, list) else None)
    owner = owner or _technique_owner_label(modification.get("description"))
    if owner is None and len(item.get("modifications", ())) == 1:
        owner = _technique_owner_label(item.get("description"))
    if owner:
        properties["technique_owner_label"] = owner
    return properties


def _is_projectile_capacity_error(error: BaseException) -> bool:
    """Recognize the known guard through the database driver's exception wrappers."""
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        if str(error) == "projectile units are unknown or nonfinite":
            return True
        error = error.__cause__ or error.__context__
    return False


async def validate_materialized_inventory(context: ImportContext) -> None:
    """Raise a readable decision error before leaving the PostgreSQL transaction."""
    if context.connection.dialect.name != "postgresql":
        return
    try:
        await context.connection.execute(sa.text("SELECT inventory.validate_structure()"))
        await context.connection.execute(sa.text("SELECT inventory.validate_equipment()"))
        await context.connection.execute(sa.text("SELECT inventory.validate_item_ownership()"))
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) not in {"P0001", "23514"}:
            raise
        message = equipment_database_error(exc.orig)
        if message:
            raise ApplicationValidationError(message) from exc
        if _is_projectile_capacity_error(exc.orig):
            raise ApplicationValidationError(
                copy_text("dossiers.inventory_import.validate_materialized_inventory.text_01")
            ) from exc
        raise ApplicationValidationError(
            copy_text("dossiers.inventory_import.validate_materialized_inventory.text_02")
        ) from exc
