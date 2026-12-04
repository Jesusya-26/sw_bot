"""Inventory projections with typed instance capabilities and active fillings."""

from sqlalchemy import select
from sqlalchemy import true as sa_true

from sw_bot.database import models as db
from sw_bot.modules.inventory.loads import annotate_inventory_usage


async def load_inventory(connection, character_id: int, *, include_retired: bool = False) -> list[dict]:
    """Load a scoped inventory after its caller has checked dossier access."""

    modifier = db.ItemTemplate.__table__.alias("template_modifier")
    items = await _rows(
        connection,
        select(
            db.InventoryItem,
            *(column for column in db.ItemTemplate.__table__.columns if column.name != "item_template_id"),
            modifier.c.name.label("modifier_name"),
            db.ContainerProfile.capacity_unit,
            db.ContainerProfile.storage_kind,
        )
        .select_from(db.InventoryItem)
        .join(db.ItemTemplate, db.ItemTemplate.item_template_id == db.InventoryItem.item_template_id)
        .outerjoin(modifier, modifier.c.item_template_id == db.ItemTemplate.modifier_template_id)
        .outerjoin(db.ContainerProfile, db.ContainerProfile.item_template_id == db.ItemTemplate.item_template_id)
        .where(db.InventoryItem.character_id == character_id)
        .where(sa_true() if include_retired else db.InventoryItem.retired_at.is_(None))
        .order_by(db.InventoryItem.inventory_item_id),
    )
    if not items:
        return []
    by_id = {item["inventory_item_id"]: item for item in items}
    item_ids = tuple(by_id)
    author = db.Character.__table__.alias("modification_author")
    owner = db.Character.__table__.alias("modification_technique_owner")
    for item in items:
        item.update(
            catalog_name=item["name"],
            catalog_weight=item["weight"],
            modifications=[],
            sealing_profile=None,
            mount_host=None,
            sealed_technique=None,
            container_profile=None,
            component_profile=None,
            contained_characters=[],
            is_puppet=False,
            is_remains=False,
        )
    for modification in await _rows(
        connection,
        select(db.ItemModification, author.c.name.label("author_name"), owner.c.name.label("technique_owner_name"))
        .select_from(db.ItemModification)
        .outerjoin(author, author.c.character_id == db.ItemModification.author_character_id)
        .outerjoin(owner, owner.c.character_id == db.ItemModification.technique_owner_character_id)
        .where(db.ItemModification.inventory_item_id.in_(item_ids))
        .order_by(db.ItemModification.item_modification_id),
    ):
        by_id[modification["inventory_item_id"]]["modifications"].append(modification)

    await _load_sealing_profiles(connection, by_id)
    await _load_mounts(connection, by_id)
    await _load_fillings(connection, by_id)
    await _load_catalog_profiles(connection, by_id)
    annotate_inventory_usage([item for item in items if item["retired_at"] is None])
    return items


async def _rows(connection, statement) -> list[dict]:
    """Convert SQL row mappings into dictionaries ready for instance annotations."""
    return [dict(row) for row in (await connection.execute(statement)).mappings()]


async def _load_catalog_profiles(connection, by_id: dict) -> None:
    """Attach shared storage and component definitions, puppets, remains and passengers."""
    template_ids = {item["item_template_id"] for item in by_id.values()}
    for model, key in ((db.ContainerProfile, "container_profile"), (db.PuppetComponentProfile, "component_profile")):
        profiles = {
            row["item_template_id"]: row
            for row in await _rows(connection, select(model).where(model.item_template_id.in_(template_ids)))
        }
        for item in by_id.values():
            item[key] = profiles.get(item["item_template_id"])
    item_ids = tuple(by_id)
    for row in await _rows(
        connection, select(db.PuppetAssembly).where(db.PuppetAssembly.inventory_item_id.in_(item_ids))
    ):
        by_id[row["inventory_item_id"]].update(is_puppet=True, puppet_assembly=row)
    for row in await _rows(
        connection,
        select(db.CharacterRemains).where(
            db.CharacterRemains.inventory_item_id.in_(item_ids), db.CharacterRemains.retired_at.is_(None)
        ),
    ):
        by_id[row["inventory_item_id"]].update(is_remains=True, remains=row)
    for row in await _rows(
        connection,
        select(db.ContainedCharacter).where(
            db.ContainedCharacter.container_item_id.in_(item_ids), db.ContainedCharacter.released_at.is_(None)
        ),
    ):
        by_id[row["container_item_id"]]["contained_characters"].append(row)


async def _load_sealing_profiles(connection, by_id: dict) -> None:
    """Attach personal grants with the permitted character, talent and sealing operation."""
    item_ids = tuple(by_id)
    operation = db.CombatTechnique.__table__.alias("sealing_operation")
    allowed = db.Character.__table__.alias("permitted_character")
    for profile in await _rows(
        connection,
        select(
            db.InstanceSealingProfile,
            db.CharacterFeature.name.label("source_feature_name"),
            allowed.c.name.label("allowed_character_name"),
            operation.c.name.label("operation_name"),
            operation.c.rank.label("operation_rank"),
        )
        .select_from(db.InstanceSealingProfile)
        .join(db.CharacterFeature, db.CharacterFeature.feature_id == db.InstanceSealingProfile.source_feature_id)
        .join(allowed, allowed.c.character_id == db.InstanceSealingProfile.allowed_character_id)
        .outerjoin(operation, operation.c.combat_technique_id == db.InstanceSealingProfile.sealing_technique_id)
        .where(db.InstanceSealingProfile.inventory_item_id.in_(item_ids)),
    ):
        profile["sealing_technique"] = (
            {"name": profile.pop("operation_name"), "rank": profile.pop("operation_rank")}
            if profile["sealing_technique_id"] is not None
            else None
        )
        by_id[profile["inventory_item_id"]]["sealing_profile"] = profile


async def _load_mounts(connection, by_id: dict) -> None:
    """Attach active installations and count the slots occupied by their components."""
    item_ids = tuple(by_id)
    for host in await _rows(
        connection, select(db.ItemMountHost).where(db.ItemMountHost.inventory_item_id.in_(item_ids))
    ):
        host["slots_used"] = 0
        by_id[host["inventory_item_id"]]["mount_host"] = host
    for installation in await _rows(
        connection,
        select(db.ItemMountInstallation, db.PuppetComponentProfile.slot_cost)
        .select_from(db.ItemMountInstallation)
        .join(db.InventoryItem, db.InventoryItem.inventory_item_id == db.ItemMountInstallation.component_item_id)
        .join(
            db.PuppetComponentProfile, db.PuppetComponentProfile.item_template_id == db.InventoryItem.item_template_id
        )
        .where(db.ItemMountInstallation.host_item_id.in_(item_ids), db.ItemMountInstallation.removed_at.is_(None)),
    ):
        host = by_id[installation["host_item_id"]]["mount_host"]
        host["slots_used"] += installation["slot_cost"]
        component = by_id.get(installation["component_item_id"])
        if component is not None:
            component["installation"] = installation


async def _load_fillings(connection, by_id: dict) -> None:
    """Attach active sealed techniques and the historical details of their preparation."""
    item_ids = tuple(by_id)
    operation = db.CombatTechnique.__table__.alias("sealing_operation")
    sealed_by = db.Character.__table__.alias("sealed_by")
    owner = db.Character.__table__.alias("sealed_technique_owner")
    for filling in await _rows(
        connection,
        select(
            db.SealedTechnique.sealed_technique_id,
            db.SealedTechnique.is_artisan_prepared,
            db.SealedTechnique.container_item_id,
            db.SealedTechnique.technique_id,
            db.SealedTechnique.sealing_technique_id,
            db.SealedTechnique.technique_owner_label,
            db.SealedTechnique.technique_owner_character_id,
            db.SealedTechnique.technique_owner_ninjutsu,
            db.SealedTechnique.sealed_by_character_id,
            db.SealedTechnique.sealed_by_ninjutsu,
            db.SealedTechnique.sealed_by_label,
            owner.c.name.label("technique_owner_name"),
            db.SealedTechnique.source_feature_id,
            db.CharacterFeature.name.label("source_feature_name"),
            db.CombatTechnique.name,
            db.CombatTechnique.rank,
            db.CombatTechnique.technique_type,
            db.CombatTechnique.technique_subtype,
            db.CombatTechnique.description,
            operation.c.name.label("operation_name"),
            operation.c.rank.label("operation_rank"),
            sealed_by.c.name.label("sealed_by_name"),
        )
        .select_from(db.SealedTechnique)
        .join(db.CombatTechnique, db.CombatTechnique.combat_technique_id == db.SealedTechnique.technique_id)
        .outerjoin(operation, operation.c.combat_technique_id == db.SealedTechnique.sealing_technique_id)
        .outerjoin(db.CharacterFeature, db.CharacterFeature.feature_id == db.SealedTechnique.source_feature_id)
        .outerjoin(sealed_by, sealed_by.c.character_id == db.SealedTechnique.sealed_by_character_id)
        .outerjoin(owner, owner.c.character_id == db.SealedTechnique.technique_owner_character_id)
        .where(db.SealedTechnique.container_item_id.in_(item_ids), db.SealedTechnique.consumed_at.is_(None)),
    ):
        by_id[filling["container_item_id"]]["sealed_technique"] = {
            "sealed_technique_id": filling["sealed_technique_id"],
            "is_artisan_prepared": filling["is_artisan_prepared"],
            "technique_id": filling["technique_id"],
            "sealing_technique_id": filling["sealing_technique_id"],
            "technique_owner_label": filling["technique_owner_label"],
            "sealed_by": filling["sealed_by_name"],
            **{
                key: filling[key]
                for key in (
                    "technique_owner_character_id",
                    "technique_owner_name",
                    "technique_owner_ninjutsu",
                    "sealed_by_character_id",
                    "sealed_by_name",
                    "sealed_by_ninjutsu",
                    "sealed_by_label",
                )
            },
            "technique": {
                key: filling[key] for key in ("name", "rank", "technique_type", "technique_subtype", "description")
            },
            "sealing_technique": (
                {"name": filling["operation_name"], "rank": filling["operation_rank"]}
                if filling["operation_name"]
                else None
            ),
            "source_feature_id": filling["source_feature_id"],
            "source_feature_name": filling["source_feature_name"],
            "remaining_uses": 1,
        }
