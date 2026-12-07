"""Aggregate reads, fingerprints and audited writes for catalog administration."""

import hashlib
import json
from copy import deepcopy
from datetime import date, datetime
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.sql.functions import count as sql_count

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.database import models as db
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.admin_contract import PROFILES, catalog_model
from sw_bot.modules.catalogs.deletion import (
    catalog_entry_available,
    dependency_groups,
    detach_dossiers,
    incoming_columns,
)
from sw_bot.modules.catalogs.element_controls import (
    element_control_code,
    eligible_control_stats,
    sync_element_control,
)
from sw_bot.modules.catalogs.equipment_stats import validate_equipped_stat_references
from sw_bot.modules.characters.equipment_stats import _modifiers, _template_definitions
from sw_bot.modules.workflow.storage import add, one


def json_value(value):
    """Make persisted previews stable across drivers and process restarts."""
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: json_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [json_value(item) for item in value]
    return value


def fingerprint(value):
    """Bind confirmation to all fields and both optional item profiles."""
    encoded = json.dumps(json_value(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def changes(before, after):
    """Return field-level differences for the human confirmation screen."""
    result = []
    for group in after:
        old = (before or {}).get(group) or {}
        new = after[group] or {}
        for name in sorted(old.keys() | new.keys()):
            if name in {"abilities", "related_elements", "source_url", "source_sha256", "maintenance_cost_override"}:
                continue
            if old.get(name) != new.get(name):
                result.append({"path": f"{group}.{name}", "before": old.get(name), "after": new.get(name)})
    return result


async def read_entry(connection, kind, entry_id, *, lock=False):
    """Load one definition and its profile rows in a consistent transaction."""
    model = catalog_model(kind)
    key = next(iter(model.__table__.primary_key.columns))
    row = await one(connection, model, sa.and_(key == entry_id, catalog_entry_available(kind, key)), lock=lock)
    if row is None:
        raise ApplicationValidationError(copy_text("catalogs.admin_storage.read_entry.text_01"))
    fields = {
        col.name: row[col.name]
        for col in model.__table__.columns
        if not col.primary_key and col.name not in {"created_at", "updated_at"}
    }
    values = {"fields": json_value(fields)}
    if kind == "item":
        for prefix, profile_model in PROFILES.items():
            profile = await one(connection, profile_model, profile_model.item_template_id == entry_id, lock=lock)
            values[prefix] = (
                json_value({name: value for name, value in profile.items() if name != "item_template_id"})
                if profile
                else None
            )
    result = {
        "kind": kind,
        "entry_id": entry_id,
        "name": row["name"],
        "values": values,
        "revision": fingerprint(values),
        "usage_count": await usage_count(connection, model, entry_id),
    }
    if kind == "item":
        definitions = await _template_definitions(connection, [{"item_template_id": entry_id, **fields}])
        result["effective_stat_modifiers"] = _modifiers(entry_id, definitions)
    return result


async def usage_count(connection, model, entry_id, *, exclude=()):
    """Count references without projecting any character's private contents."""
    count = 0
    for column in incoming_columns(model, exclude):
        count += (
            await connection.execute(sa.select(sql_count()).select_from(column.table).where(column == entry_id))
        ).scalar_one()
    return count


def _owned_columns(kind):
    """Identify item profile references removed with their owning catalog item."""
    return tuple(profile.__table__.c.item_template_id for profile in PROFILES.values()) if kind == "item" else ()


async def _element_dependencies(connection, row, groups, reference_keys, writes):
    """Include element codes stored in clan lists and references through linked stat types."""
    code = row["values"]["fields"]["code"]
    clans = (await connection.execute(sa.select(db.Clan.clan_id, db.Clan.name, db.Clan.related_elements))).all()
    related_clans = [
        (identifier, name)
        for identifier, name, related in clans
        if any(entry == code or isinstance(entry, dict) and entry.get("code") == code for entry in (related or []))
    ]
    if related_clans:
        groups.append(
            {
                "scope": "blocked",
                "label": "Связанные способности кланов",
                "count": len(related_clans),
                "entries": [{"label": name} for _, name in related_clans[:30]],
            }
        )
        reference_keys.append(["related_clans", sorted(identifier for identifier, _ in related_clans)])
    stat = await one(connection, db.StatType, db.StatType.element_id == row["entry_id"])
    if stat:
        if stat["code"] != element_control_code(code):
            groups.append(
                {
                    "scope": "blocked",
                    "label": "Связанный контроль чакры",
                    "count": 1,
                    "entries": [{"label": stat["name"]}],
                }
            )
            reference_keys.append(["control", stat["stat_type_id"]])
            return stat
        stat_groups, stat_keys, stat_writes = await dependency_groups(connection, db.StatType, stat["stat_type_id"], ())
        groups.extend(stat_groups)
        reference_keys.extend(stat_keys)
        writes.extend(stat_writes)
        maps = (
            await connection.execute(
                sa.select(
                    db.ItemTemplate.item_template_id, db.ItemTemplate.name, db.ItemTemplate.equipped_stat_modifiers
                )
            )
        ).all()
        equipment = [(identifier, name) for identifier, name, modifiers in maps if stat["code"] in (modifiers or {})]
        if equipment:
            groups.append(
                {
                    "scope": "blocked",
                    "label": "Бонус контроля чакры от снаряжения",
                    "count": len(equipment),
                    "entries": [{"label": name} for _, name in equipment[:30]],
                }
            )
            reference_keys.append(["control", stat["stat_type_id"], sorted(identifier for identifier, _ in equipment)])
    return stat


async def _deletion_dependencies(connection, row):
    """Collect dependency groups, revision keys, and write actions for a catalog deletion."""
    kind, entry_id = row["kind"], row["entry_id"]
    owned = _owned_columns(kind)
    exclusions = owned + ((db.StatType.__table__.c.element_id,) if kind == "element" else ())
    groups, keys, writes = await dependency_groups(connection, catalog_model(kind), entry_id, exclusions)
    stat = await _element_dependencies(connection, row, groups, keys, writes) if kind == "element" else None
    counts = {
        scope: sum(group["count"] for group in groups if group["scope"] == scope)
        for scope in ("dossier", "history", "blocked")
    }
    return {"groups": groups, "counts": counts, "revision": fingerprint([row["revision"], keys])}, writes, stat


async def deletion_preview(connection, kind, entry_id):
    """Return the uses that will be removed, retained, or need manual attention."""
    row = await read_entry(connection, kind, entry_id)
    report, _, _ = await _deletion_dependencies(connection, row)
    return report


# pylint: disable-next=too-many-arguments,too-many-locals
async def remove_entry(connection, actor, kind, entry_id, expected_revision, *, impact_revision=None):
    """Delete a record after explicit confirmation of any dossier and historical dependencies."""
    model = catalog_model(kind)
    key = next(iter(model.__table__.primary_key.columns))
    row = await read_entry(connection, kind, entry_id, lock=True)
    if row["revision"] != expected_revision:
        raise ConflictError("Запись изменилась. Откройте её заново перед удалением.")
    report, writes, stat = await _deletion_dependencies(connection, row)
    counts = report["counts"]
    if impact_revision is not None and impact_revision != report["revision"]:
        raise ConflictError("Связи записи изменились. Проверьте их перед удалением.")
    if counts["blocked"]:
        raise ApplicationValidationError(
            "Сначала устраните связи с другими игровыми записями, указанными при удалении."
        )
    if impact_revision is None and (counts["dossier"] or counts["history"]):
        raise ApplicationValidationError("Запись связана с досье или историей. Подтвердите удаление со связями.")
    owned = _owned_columns(kind)
    try:
        detached = await detach_dossiers(connection, writes)
        excluded = owned + ((db.StatType.__table__.c.element_id,) if stat else ())
        retained = bool(await usage_count(connection, model, entry_id, exclude=excluded))
        if stat:
            retained = retained or bool(await usage_count(connection, db.StatType, stat["stat_type_id"]))
        if retained and hasattr(model, "is_active"):
            await connection.execute(sa.update(model).where(key == entry_id).values(is_active=False))
        if not retained:
            for column in owned:
                await connection.execute(sa.delete(column.table).where(column == entry_id))
            if stat:
                await connection.execute(sa.delete(db.StatType).where(db.StatType.stat_type_id == stat["stat_type_id"]))
            await connection.execute(sa.delete(model).where(key == entry_id))
        if kind in {"item", "combat"} and writes:
            await validate_inventory(connection)
        elif connection.dialect.name == "postgresql":
            await connection.execute(sa.text("SET CONSTRAINTS ALL IMMEDIATE"))
    except IntegrityError as exc:
        raise ApplicationValidationError("Связанные игровые данные не позволяют удалить запись.") from exc
    await add(
        connection,
        db.CatalogChange,
        actor_user_id=actor.user_id,
        kind=kind,
        entry_id=entry_id,
        before=row["values"],
        after=json_value({**({"removed": True} if retained else {}), **({"detached": detached} if detached else {})}),
    )


# pylint: disable-next=too-many-locals,too-many-branches
async def validate_references(connection, kind, values, entry_id=None):
    """Check foreign targets before execution so a bad ID gets a useful response."""
    models = {"fields": catalog_model(kind), **(PROFILES if kind == "item" else {})}
    if kind == "item":
        await validate_equipped_stat_references(connection, values["fields"].get("equipped_stat_modifiers"))
        extra_ids = values["fields"].get("additional_user_ids") or []
        if extra_ids:
            known = set(
                (
                    await connection.execute(
                        sa.select(db.TelegramUser.user_id).where(
                            db.TelegramUser.user_id.in_([int(value) for value in extra_ids])
                        )
                    )
                ).scalars()
            )
            if known != set(map(int, extra_ids)):
                raise ApplicationValidationError("Выберите существующих игроков для уникального предмета.")
    if kind == "element" and entry_id is not None:
        known = [stage["code"] for stage in values["fields"]["stages"]]
        referenced = (
            await connection.execute(
                sa.select(db.CharacterElement.stage_code)
                .where(
                    db.CharacterElement.element_id == entry_id,
                    db.CharacterElement.stage_code.is_not(None),
                    db.CharacterElement.stage_code.not_in(known),
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if referenced is not None:
            raise ApplicationValidationError("Эта стадия уже указана в досье персонажа. Можно изменить её описание.")
    if kind == "combat" and values["fields"].get("chakra_control_stat_id") is not None:
        eligible = {row["stat_type_id"] for row in await eligible_control_stats(connection)}
        if values["fields"]["chakra_control_stat_id"] not in eligible:
            raise ApplicationValidationError(copy_text("catalogs.admin_storage.validate_references.text_01"))
    if kind == "item":
        for parent_id in (values["fields"].get("base_template_id"), values["fields"].get("modifier_template_id")):
            if parent_id is not None:
                parent = await one(connection, db.ItemTemplate, db.ItemTemplate.item_template_id == parent_id)
                if (
                    parent
                    and parent["catalog_kind"] == "unique"
                    and (
                        values["fields"].get("owner_user_id") != parent["owner_user_id"]
                        or values["fields"].get("additional_user_ids") != parent["additional_user_ids"]
                    )
                ):
                    raise ApplicationValidationError(copy_text("item_proposal.private_denied"))
    for prefix, model in models.items():
        fields = values.get(prefix)
        if fields is None:
            continue
        for column in model.__table__.columns:
            value = fields.get(column.name)
            if value is None or column.primary_key:
                continue
            for foreign in column.foreign_keys:
                if (
                    await connection.execute(sa.select(foreign.column).where(foreign.column == value))
                ).scalar_one_or_none() is None:
                    raise ApplicationValidationError(
                        copy_text("catalogs.admin_storage.validate_references.text_02", prefix=prefix, name=column.name)
                    )
            if (
                column.name in {"requires_component_template_id", "base_template_id", "modifier_template_id"}
                and value == entry_id
            ):
                raise ApplicationValidationError(copy_text("catalogs.admin_storage.validate_references.text_03"))
    if kind == "item" and entry_id is not None:
        pending = {
            value
            for name in ("base_template_id", "modifier_template_id")
            if (value := values["fields"].get(name)) is not None
        }
        visited = set()
        while pending:
            if entry_id in pending or len(visited) > 1000:
                raise ApplicationValidationError(copy_text("catalogs.admin_storage.validate_references.text_04"))
            visited.update(pending)
            rows = (
                await connection.execute(
                    sa.select(db.ItemTemplate.base_template_id, db.ItemTemplate.modifier_template_id).where(
                        db.ItemTemplate.item_template_id.in_(pending)
                    )
                )
            ).all()
            pending = {value for row in rows for value in row if value is not None} - visited


async def lock_catalog_writes(connection):
    """Serialize direct catalog commits before checking names and target revisions."""
    if connection.dialect.name == "postgresql":
        await connection.execute(sa.text("SELECT pg_advisory_xact_lock(7369210400281)"))


async def find_names(connection, kind, name, *, owner_user_id=None):
    """Use Python case folding to match Cyrillic consistently on every driver."""
    model = catalog_model(kind)
    key = next(iter(model.__table__.primary_key.columns))
    query = sa.select(key, model.name).where(catalog_entry_available(kind, key)).order_by(key)
    if kind == "item":
        query = query.where(model.owner_user_id == owner_user_id)
    rows = (await connection.execute(query)).mappings()
    return [
        {"entry_id": row[key.name], "name": row["name"]}
        for row in rows
        if row["name"].strip().casefold() == name.strip().casefold()
    ]


def changes_name(before, after):
    """Allow editing preexisting duplicates without introducing a new name collision."""
    return (
        before is None
        or before["fields"]["name"].strip().casefold() != after["fields"]["name"].strip().casefold()
        or before["fields"].get("owner_user_id") != after["fields"].get("owner_user_id")
    )


# Keep the target, its optimistic revision and the optional source batch explicit.
# pylint: disable-next=too-many-arguments
async def write_entry(connection, actor, kind, values, *, entry_id=None, expected_revision=None, batch_id=None):
    """Write only a validated aggregate and append its immutable change evidence."""
    before = None
    model = catalog_model(kind)
    key = next(iter(model.__table__.primary_key.columns))
    if entry_id is not None:
        existing = await read_entry(connection, kind, entry_id, lock=True)
        if not expected_revision or existing["revision"] != expected_revision:
            raise ConflictError(copy_text("catalogs.admin_storage.write_entry.text_01"))
        before = existing["values"]
    duplicates = []
    if changes_name(before, values):
        duplicates = [
            row
            for row in await find_names(
                connection, kind, values["fields"]["name"], owner_user_id=values["fields"].get("owner_user_id")
            )
            if row["entry_id"] != entry_id
        ]
    if duplicates:
        raise ConflictError(copy_text("catalogs.admin_storage.write_entry.text_02"))
    await validate_references(connection, kind, values, entry_id)
    if before == values:
        return existing
    if entry_id is None:
        entry_id = await add(connection, model, **values["fields"])
    else:
        await connection.execute(sa.update(model).where(key == entry_id).values(**values["fields"]))
    if kind == "item":
        await _write_profiles(connection, entry_id, values)
    if kind == "element":
        element = await one(connection, db.Element, db.Element.element_id == entry_id)
        await sync_element_control(connection, element)
    result = await read_entry(connection, kind, entry_id)
    await add(
        connection,
        db.CatalogChange,
        actor_user_id=actor.user_id,
        kind=kind,
        entry_id=entry_id,
        before=before,
        after=deepcopy(result["values"]),
        source_batch_id=batch_id,
    )
    return result


async def _write_profiles(connection, entry_id, values):
    """Persist profile replacement independently of character-owned item overrides."""
    for prefix, model in PROFILES.items():
        profile = values[prefix]
        old = await one(connection, model, model.item_template_id == entry_id)
        if profile is None:
            if old:
                await connection.execute(sa.delete(model).where(model.item_template_id == entry_id))
        elif old:
            await connection.execute(sa.update(model).where(model.item_template_id == entry_id).values(**profile))
        else:
            await add(connection, model, item_template_id=entry_id, **profile)


async def validate_inventory(connection):
    """Check changes against existing owned inventory before committing shared facts."""
    if connection.dialect.name == "postgresql":
        await connection.execute(sa.text("SELECT inventory.validate_structure()"))
        await connection.execute(sa.text("SELECT inventory.validate_equipment()"))
        await connection.execute(sa.text("SELECT inventory.validate_item_ownership()"))
        await connection.execute(sa.text("SET CONSTRAINTS ALL IMMEDIATE"))
