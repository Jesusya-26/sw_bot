"""Resolve and apply additive personal puppet blocks in a reviewed target dossier."""

from collections import defaultdict
from decimal import Decimal

import sqlalchemy as sa

from sw_bot.application.errors import ConflictError
from sw_bot.database import models as db
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.import_contract import name_key
from sw_bot.modules.dossiers.target_text import cell, reject
from sw_bot.modules.economy.effect_handlers.validation import decimal_value
from sw_bot.modules.workflow.storage import add


async def _components(connection, owner_id, template_ids=None, *, lock=False):
    """Resolve visible component definitions for preview or application."""
    template, profile = db.ItemTemplate, db.PuppetComponentProfile
    query = (
        sa.select(template.item_template_id, template.name, profile.slot_cost)
        .join(profile, profile.item_template_id == template.item_template_id)
        .where(
            template.is_active.is_(True),
            sa.or_(template.catalog_kind != "unique", template.owner_user_id == owner_id),
        )
    )
    if template_ids is not None:
        query = query.where(template.item_template_id.in_(template_ids))
    if lock:
        query = query.order_by(template.item_template_id).with_for_update(read=True)
    return [dict(row) for row in (await connection.execute(query)).mappings()]


async def resolve_target_puppets(connection, owner_id, puppets):
    """Resolve each named module against existing components of the target owner's catalog."""
    catalog = defaultdict(list)
    if any(puppet["modules"] for puppet in puppets):
        for component in await _components(connection, owner_id):
            catalog[name_key(component["name"])].append(component)
    resolved = []
    for puppet in puppets:
        modules = []
        for module in puppet["modules"]:
            matches = catalog[name_key(module["name"])]
            if len(matches) != 1:
                reject(f"Для модуля «{module['name'][:80]}» нет единственного совпадения среди доступных модулей.")
            quantity = decimal_value(module["quantity"], nonzero=True)
            if Decimal(quantity) < 0:
                reject("Количество модулей должно быть больше нуля.")
            modules.append({**matches[0], "quantity": quantity})
        resolved.append({"name": puppet["name"], "modules": modules})
    return resolved


def target_puppet_preview(puppet):
    """Describe the inventory to be created and the slot count that was reviewed."""
    modules = puppet["modules"]
    slots = sum(Decimal(module["quantity"]) * module["slot_cost"] for module in modules)
    return {
        "label": f"Марионетка «{puppet['name']}»",
        "before": None,
        "after": "\n".join(
            [f"Слоты: {cell(slots)}"] + [f"{module['name']} ×{cell(Decimal(module['quantity']))}" for module in modules]
        ),
    }


async def target_puppets_current(connection, owner_id, puppets, *, lock=False):
    """Check that the reviewed module names, eligibility and costs still match the catalog."""
    modules = [module for puppet in puppets for module in puppet["modules"]]
    if not modules:
        return True
    ids = {module["item_template_id"] for module in modules}
    components = {row["item_template_id"]: row for row in await _components(connection, owner_id, ids, lock=lock)}
    return all(
        components.get(module["item_template_id"]) == {key: value for key, value in module.items() if key != "quantity"}
        for module in modules
    )


async def apply_target_puppets(connection, row, snapshot):
    """Create personal puppet storage and assign new inventory in the decision transaction."""
    puppets = snapshot["target_puppets"]
    owner_id = snapshot.get("target_owner_user_id", row["submitter_user_id"])
    if not await target_puppets_current(connection, owner_id, puppets, lock=True):
        raise ConflictError(copy_text("changes.target.review_stale"))
    character_id = row["subject_character_id"]
    for puppet in puppets:
        puppet_id = await add(
            connection, db.DossierPuppet, character_id=character_id, name=puppet["name"], description=""
        )
        for module in puppet["modules"]:
            item_id = await add(
                connection,
                db.InventoryItem,
                character_id=character_id,
                item_template_id=module["item_template_id"],
                location="carried",
                quantity=Decimal(module["quantity"]),
                source_request_id=row["request_id"],
            )
            await connection.execute(
                sa.insert(db.DossierPuppetModule).values(
                    inventory_item_id=item_id, character_id=character_id, puppet_id=puppet_id
                )
            )
