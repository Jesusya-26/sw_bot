"""Inspect historical authorship and projectile capacity without materializing items."""

from collections import defaultdict
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from sw_bot.database import models as m
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.authors import is_self_author
from sw_bot.modules.catalogs.references import import_references
from sw_bot.modules.dossiers.contracts import DossierSnapshot
from sw_bot.modules.dossiers.sealed_technique_preflight import sealed_technique_issues
from sw_bot.modules.inventory.authorship import snapshot_authorship
from sw_bot.modules.inventory.equipment import equipment_issues
from sw_bot.modules.inventory.equipment_catalog import equipment_definitions


# pylint: disable-next=too-many-locals
async def validate_inventory_preflight(
    connection: AsyncConnection,
    snapshot: DossierSnapshot,
    resolutions: Mapping[str, Any],
    references: Mapping[str, int | None],
) -> list[str]:
    """Check attribution and direct cargo using the accepted import's resolved facts."""
    issues = await _modification_authorship_issues(connection, snapshot, resolutions, references)
    if snapshot.puppets:
        issues.extend(await _puppet_module_issues(connection, snapshot, references))
    payload = snapshot.to_dict()
    paths = {f"inventory.{index}.name" for index in range(len(snapshot.inventory))}
    template_ids = {references[path] for path in paths if references.get(path) is not None}
    templates = {
        row["item_template_id"]: row
        for row in (
            await connection.execute(
                sa.select(m.ItemTemplate.__table__).where(m.ItemTemplate.item_template_id.in_(template_ids))
            )
        ).mappings()
    }
    profiles = {
        row["item_template_id"]: row
        for row in (
            await connection.execute(
                sa.select(m.ContainerProfile.__table__).where(
                    m.ContainerProfile.item_template_id.in_(template_ids),
                )
            )
        ).mappings()
    }
    source_metadata = {path: metadata for path, kind, _, metadata in import_references(payload) if kind == "item"}
    facts = {}
    children = defaultdict(list)
    for index, item in enumerate(snapshot.inventory):
        path = f"inventory.{index}.name"
        if path in references:
            template_id = references[path]
            if template_id is not None:
                facts[index] = templates[template_id]
            elif resolutions.get(path, {}).get("create_new") is True:
                facts[index] = {
                    **source_metadata[path],
                    **resolutions[path].get("metadata", {}),
                    "item_template_id": -index - 1,
                }
        if item["parent_key"] and (snapshot.schema_version == 1 or item.get("placement_kind") == "stored"):
            children[item["parent_key"]].append((index, item))
    definitions = await equipment_definitions(connection, list(facts.values()))
    worn = [
        {**snapshot.inventory[index], "inventory_item_id": index, "item_template_id": fact["item_template_id"]}
        for index, fact in facts.items()
    ]
    issues.extend(
        copy_text("equipment.preflight_issue", path=f"inventory.{index}.location", message=message)
        for index, message in equipment_issues(worn, definitions)
    )
    for index, parent in enumerate(snapshot.inventory):
        profile = profiles.get(references.get(f"inventory.{index}.name"))
        if (
            profile is not None
            and profile["storage_kind"] == "physical"
            and profile["capacity_unit"] == "projectile"
            and children[parent["key"]]
        ):
            issues.extend(_projectile_issues(index, parent, profile, facts, children[parent["key"]]))
    issues.extend(await sealed_technique_issues(connection, snapshot, resolutions, references, facts, profiles))
    return issues


async def _puppet_module_issues(connection, snapshot, references):
    """Require each assigned module to resolve to a catalog component with a slot cost."""
    assigned = {key for puppet in snapshot.puppets for key in puppet["module_keys"]}
    modules = {
        index: references.get(f"inventory.{index}.name")
        for index, item in enumerate(snapshot.inventory)
        if item["key"] in assigned
    }
    valid = await connection.execute(
        sa.select(m.PuppetComponentProfile.item_template_id).where(
            m.PuppetComponentProfile.item_template_id.in_({value for value in modules.values() if value is not None})
        )
    )
    templates = {row[0] for row in valid}
    return [
        f"inventory.{index}.name: Для марионетки выберите модуль из справочника с указанной стоимостью в слотах."
        for index, template_id in modules.items()
        if template_id not in templates
    ]


async def _modification_authorship_issues(connection, snapshot, resolutions, references):
    """Require the same known-author evidence that materialization will capture."""
    imported_ninjutsu = await _imported_ninjutsu(connection, snapshot, references)
    issues = []
    for index, item in enumerate(snapshot.inventory):
        for modification_index, modification in enumerate(item["modifications"]):
            path = f"inventory.{index}.modifications.{modification_index}.author"
            if path not in references:
                continue
            label = modification.get("author")
            try:
                if is_self_author(label, snapshot.profile["name"], resolutions.get(path)):
                    _, value = await snapshot_authorship(connection, label=label)
                    if value is None:
                        _, value = await snapshot_authorship(connection, ninjutsu=imported_ninjutsu)
                    missing = value is None
                else:
                    await snapshot_authorship(connection, character_id=references[path], label=label)
                    missing = False
            except ValueError:
                missing = True
            if missing:
                issues.append(
                    copy_text("dossiers.inventory_preflight._modification_authorship_issues.text_01", path=path)
                )
    return issues


async def _imported_ninjutsu(connection, snapshot, references):
    """Project the imported self stat while retaining every unknown component."""
    stat_ids = {references.get(f"stats.{index}.code") for index in range(len(snapshot.stats))} - {None}
    if not stat_ids:
        return None
    ninjutsu_ids = set(
        (
            await connection.execute(
                sa.select(m.StatType.stat_type_id).where(
                    m.StatType.stat_type_id.in_(stat_ids), m.StatType.code == "ninjutsu"
                )
            )
        ).scalars()
    )
    for index, stat in enumerate(snapshot.stats):
        if references.get(f"stats.{index}.code") in ninjutsu_ids:
            components = [stat[field] for field in ("base", "bonus", "temporary")]
            return None if None in components else sum(Decimal(value) for value in components)
    return None


# pylint: disable-next=too-many-locals
def _projectile_issues(index, parent, profile, facts, children):
    """Report catalog gaps and per-compartment overflow on editable dossier paths."""
    loads = defaultdict(Decimal)
    issues = []
    for child_index, child in children:
        path = f"inventory.{child_index}"
        compartment = child.get("compartment_index")
        valid_compartment = (
            (compartment is None and profile["compartment_count"] == 1)
            or compartment is not None
            and 1 <= compartment <= profile["compartment_count"]
        )
        if not valid_compartment:
            issues.append(
                copy_text(
                    "dossiers.inventory_preflight._projectile_issues.text_01",
                    path=path,
                    name=child["name"],
                    name_2=parent["name"],
                    compartment_count=profile["compartment_count"],
                )
            )
        if child_index not in facts:
            continue
        factor = _positive_decimal(facts[child_index].get("projectiles_per_unit"))
        if factor is None:
            issues.append(
                copy_text(
                    "dossiers.inventory_preflight._projectile_issues.text_02",
                    path=path,
                    name=child["name"],
                    name_2=parent["name"],
                )
            )
            continue
        quantity = _positive_decimal(child["quantity"])
        if valid_compartment and quantity is not None:
            loads[compartment or 1] += quantity * factor
    if profile["capacity_mode"] == "bounded":
        capacity = _positive_decimal(facts[index].get("capacity"))
        if capacity is None:
            issues.append(
                copy_text("dossiers.inventory_preflight._projectile_issues.text_03", index=index, name=parent["name"])
            )
        else:
            for compartment, load in sorted(loads.items()):
                if load > capacity:
                    issues.append(
                        copy_text(
                            "dossiers.inventory_preflight._projectile_issues.text_04",
                            index=index,
                            name=parent["name"],
                            compartment=compartment,
                            value=load.normalize(),
                            value_2=capacity.normalize(),
                        )
                    )
    return issues


def _positive_decimal(value: Any) -> Decimal | None:
    """Keep missing and nonfinite measurements unknown rather than inventing a factor."""
    if value is None or isinstance(value, bool):
        return None
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        return None
    return result if result.is_finite() and result > 0 else None
