"""Describe catalog dependencies and remove the supported dossier links."""

import sqlalchemy as sa
from sqlalchemy.sql.functions import now as sql_now

from sw_bot.application.errors import ConflictError
from sw_bot.database import models as db
from sw_bot.database.base import DeclarativeBase

CATALOG_KINDS = frozenset({"combat", "social", "item", "clan", "element"})
DOSSIER_LINKS = {
    "character_combat_techniques": "Боевые техники в досье",
    "character_social_techniques": "Социальные техники в досье",
    "character_elements": "Стихии и способности в досье",
    "character_stats": "Контроль чакры в досье",
    "characters": "Клан в профиле персонажа",
}
LABELS = {
    "combat_technique_imports": "История импорта боевых техник",
    "catalog_entry_origins": "Источники пакетного импорта",
    "lineage_catalog_origins": "Источники импорта кланов и способностей",
    "inventory_items": "Предметы в инвентаре",
    "sealed_techniques": "Запечатанные техники в инвентаре",
    "sealed_items": "Запечатывание предметов",
    "contained_characters": "Запечатывание персонажей",
    "instance_sealing_profiles": "Печати на снаряжении",
    "puppet_chakra_cores": "Ядра марионеток",
    "combat_techniques": "Боевые техники в справочнике",
    "social_techniques": "Социальные техники в справочнике",
    "item_templates": "Предметы в справочнике",
    "puppet_component_profiles": "Компоненты марионеток",
    "stat_types": "Характеристики",
}
REQUEST_STATUSES = {
    "pending": "на рассмотрении",
    "approved": "принята",
    "rejected": "отклонена",
    "cancelled": "отменена",
}
SAMPLE_SIZE = 30


def catalog_entry_available(kind, key):
    """Keep retained definitions readable for history and out of active catalogs."""
    if kind not in CATALOG_KINDS:
        return sa.true()
    return ~sa.exists(
        sa.select(1).where(
            db.CatalogChange.kind == kind,
            db.CatalogChange.entry_id == key,
            db.CatalogChange.after["removed"].as_boolean().is_(True),
        )
    )


def incoming_columns(model, exclude=()):
    """Find foreign key columns that can retain a catalog definition."""
    for table in DeclarativeBase.metadata.tables.values():
        for column in table.columns:
            if any(column is excluded for excluded in exclude):
                continue
            if any(foreign.column.table is model.__table__ for foreign in column.foreign_keys):
                yield column


def _inventory_removable(item):
    """Allow writing off only independent items, keeping their own history."""
    children = item.alias("active_children")
    relations = (
        (children.c.parent_item_id, children.c.retired_at.is_(None)),
        (db.SealedTechnique.container_item_id, db.SealedTechnique.consumed_at.is_(None)),
        (db.ItemMountInstallation.host_item_id, db.ItemMountInstallation.removed_at.is_(None)),
        (db.ItemMountInstallation.component_item_id, db.ItemMountInstallation.removed_at.is_(None)),
        (db.PuppetInstallation.component_item_id, db.PuppetInstallation.removed_at.is_(None)),
        (db.ContainedCharacter.container_item_id, db.ContainedCharacter.released_at.is_(None)),
        (db.SealedItem.container_item_id, db.SealedItem.released_at.is_(None)),
        (db.PuppetAssembly.inventory_item_id, sa.true()),
        (db.PuppetChakraCore.inventory_item_id, sa.true()),
        (db.CharacterRemains.inventory_item_id, sa.true()),
    )
    return sa.and_(
        item.c.placement_kind == "stored",
        *(~sa.exists(sa.select(1).where(key == item.c.inventory_item_id, active)) for key, active in relations),
    )


def _dependency_scope(table, column):
    """Separate mutable dossier data, immutable history, and other rules."""
    if table.name in DOSSIER_LINKS:
        return [("dossier", sa.true())]
    if table is db.InventoryItem.__table__:
        active = table.c.retired_at.is_(None)
        removable = _inventory_removable(table)
        return [("dossier", active & removable), ("blocked", active & ~removable), ("history", ~active)]
    if table is db.SealedTechnique.__table__:
        active = table.c.consumed_at.is_(None)
        scope = "dossier" if column is table.c.technique_id else "blocked"
        return [(scope, active), ("history", ~active)]
    if table is db.ContainedCharacter.__table__ or table is db.SealedItem.__table__:
        released = table.c.released_at.is_not(None)
        return [("history", released), ("blocked", ~released)]
    return [("history" if table.schema == db.Request.__table__.schema else "blocked", sa.true())]


def _dependency_query(table):
    """Join through known owners and request sources to readable labels."""
    character, request = db.Character.__table__, db.Request.__table__
    statement = sa.select(*(column.label(f"ref_{column.name}") for column in table.primary_key)).select_from(table)
    if table is character:
        return statement.add_columns(character.c.character_id, character.c.name)
    carrier = table.c.get("container_item_id", table.c.get("inventory_item_id"))
    if carrier is not None and table is not db.InventoryItem.__table__:
        item = db.InventoryItem.__table__
        template = db.ItemTemplate.__table__
        statement = (
            statement.outerjoin(item, item.c.inventory_item_id == carrier)
            .outerjoin(template, template.c.item_template_id == item.c.item_template_id)
            .add_columns(template.c.name.label("detail"))
        )
        owner_id = item.c.character_id
    elif "character_id" in table.c:
        owner_id = table.c.character_id
    else:
        owner_id = None
    request_key = table.c.get("request_id", table.c.get("source_request_id"))
    if request_key is not None:
        statement = statement.outerjoin(request, request.c.request_id == request_key).add_columns(
            request.c.request_id, request.c.status.label("request_status")
        )
        owner_id = (
            request.c.subject_character_id
            if owner_id is None
            else sa.func.coalesce(owner_id, request.c.subject_character_id)
        )
    if owner_id is not None:
        statement = statement.outerjoin(character, character.c.character_id == owner_id).add_columns(
            character.c.character_id, character.c.name
        )
    elif "name" in table.c:
        statement = statement.add_columns(table.c.name)
    elif table is db.CombatTechniqueImport.__table__:
        statement = statement.add_columns(table.c.snapshot.label("source"))
    elif table.name in {"catalog_entry_origins", "lineage_catalog_origins"}:
        document = db.CatalogSourceDocument.__table__
        statement = statement.join(document, document.c.source_document_id == table.c.source_document_id)
        statement = statement.add_columns(document.c.payload.label("source"))
    return statement


def _dependency_label(table, row):
    """Describe a dependency using its record name, request status, or source metadata."""
    title = row.get("name")
    request_id = row.get("request_id")
    request_status = REQUEST_STATUSES.get(row.get("request_status"))
    source = row.get("source") or {}
    source_keys = ("source_title", "title", "source_url", "url")
    source_name = next(
        (
            record[key]
            for record in (source, source.get("source"), source.get("fields"))
            if isinstance(record, dict)
            for key in (*source_keys, "name")
            if isinstance(record.get(key), str) and record[key].strip()
        ),
        None,
    )
    detail = row.get("detail") or source_name
    request = f"Заявка №{request_id}" if request_id else None
    if request_status:
        request = f"{request} ({request_status})"
    return {
        "label": " · ".join(filter(None, (title, detail, request)))
        or ("Источник импорта" if table.schema == db.Request.__table__.schema else "Связанная запись"),
        "character_id": str(row["character_id"]) if row.get("character_id") else None,
        "request_id": str(request_id) if request_id else None,
    }


async def dependency_groups(connection, model, entry_id, exclusions):
    """Collect readable samples and exact identities for a confirmation revision."""
    groups, reference_keys, dossier_writes = [], [], []
    for column in incoming_columns(model, exclusions):
        table = column.table
        for scope, condition in _dependency_scope(table, column):
            query = _dependency_query(table).where(column == entry_id, condition).order_by(*table.primary_key.columns)
            rows = (await connection.execute(query)).mappings().all()
            if not rows:
                continue
            label = DOSSIER_LINKS.get(table.name) or LABELS.get(table.name)
            if label is None:
                label = "Эффекты и данные заявок" if scope == "history" else "Связанные игровые записи"
            samples = [_dependency_label(table, row) for row in rows[:SAMPLE_SIZE]]
            groups.append({"scope": scope, "label": label, "count": len(rows), "entries": samples})
            reference_keys.append(
                [
                    table.fullname,
                    column.name,
                    scope,
                    [[row[f"ref_{key.name}"] for key in table.primary_key] for row in rows],
                ]
            )
            if scope == "dossier":
                dossier_writes.append((column, entry_id, condition, len(rows)))
    return groups, reference_keys, dossier_writes


async def detach_dossiers(connection, writes):
    """Remove live links while retaining retired inventory and used seals."""
    detached = {}
    for column, entry_id, condition, count in writes:
        table = column.table
        if table is db.Character.__table__:
            stmt = sa.update(table).values(clan_id=None, profile_version=table.c.profile_version + 1)
        elif table is db.InventoryItem.__table__:
            stmt = sa.update(table).values(retired_at=sql_now())
        elif table is db.SealedTechnique.__table__:
            stmt = sa.update(table).values(consumed_at=sql_now())
        else:
            stmt = sa.delete(table)
        tracked = tuple(
            field
            for field in (
                "character_id",
                "inventory_item_id",
                "container_item_id",
                "status",
                "source_request_id",
                "stage_code",
                "training_posts",
                "base_value",
                "bonus_value",
                "temporary_value",
            )
            if field in table.c and field not in table.primary_key.columns
        )
        returning = (*table.primary_key.columns, *(table.c[field] for field in tracked))
        result = await connection.execute(stmt.where(column == entry_id, condition).returning(*returning))
        rows = [dict(row) for row in result.mappings()]
        if len(rows) != count:
            raise ConflictError("Связи записи изменились. Проверьте их перед удалением.")
        detached.setdefault(table.name, []).extend(rows)
    return detached
