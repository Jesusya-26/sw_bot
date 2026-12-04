"""Translate reviewed modification edits into an auditable owned-item projection."""

from decimal import Decimal

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.database import models as db
from sw_bot.modules.economy.effect_handlers.validation import decimal_value, positive_id
from sw_bot.modules.inventory.rules import modification_properties
from sw_bot.modules.workflow.storage import add

MODIFICATION_TYPES = {
    "technique": "Техника",
    "poison": "Яд",
    "seal": "Печать",
    "enchantment": "Зачарование",
    "craft": "Ремесленная техника",
    "damage": "Повреждение",
    "custom": "Особая модификация",
    "other": "Другое",
}
CRAFT_TYPES = frozenset({"craft", "technique"})
OWNER_FIELDS = ("technique_owner_character_id", "technique_owner_ninjutsu")
_TEXT_FIELDS = (("name", 256), ("description", 8000))


def _text(payload, field, maximum):
    """Validate a required modification name or description against its length limit."""
    value = payload.get(field)
    if not isinstance(value, str) or not value.strip() or len(value) > maximum or "\x00" in value:
        label = "название" if field == "name" else "описание"
        raise ApplicationValidationError(f"Проверь {label} модификации. Допустимо от 1 до {maximum} знаков.")
    return value.strip()


def _owner_patch(edit):
    """Normalize the optional owner and owner-stat fields for a technique modification."""
    values = {}
    identifier, stat = OWNER_FIELDS
    if identifier in edit:
        values[identifier] = positive_id(edit[identifier])
    if stat in edit:
        value = edit[stat]
        if not isinstance(value, str):
            raise ApplicationValidationError("Укажи Ниндзюцу владельца ремесленной техники.")
        value = decimal_value(value)
        if not 0 <= Decimal(value) < 10_000_000:
            raise ApplicationValidationError("Ниндзюцу владельца должно быть от 0 до 9 999 999,999.")
        values[stat] = value
    return values


def normalize_modifications(changes):
    """Validate text, modification kinds and historical technique ownership."""
    if not isinstance(changes, list) or not 1 <= len(changes) <= 100:
        raise ApplicationValidationError("Проверь список изменений модификаций.")
    edits, seen = [], set()
    for edit in changes:
        if not isinstance(edit, dict) or set(edit) - {"id", "remove", "kind", "name", "description", *OWNER_FIELDS}:
            raise ApplicationValidationError("Проверь поля модификации.")
        owner = _owner_patch(edit)
        if "id" not in edit:
            kind = edit.get("kind")
            if (
                not isinstance(kind, str)
                or kind not in MODIFICATION_TYPES
                or set(edit) - owner.keys() != {"kind", "name", "description"}
            ):
                raise ApplicationValidationError("Выбери вид новой модификации и заполни её название и описание.")
            entry = {"kind": kind, **{key: _text(edit, key, limit) for key, limit in _TEXT_FIELDS}, **owner}
        else:
            identifier = positive_id(edit["id"])
            if identifier in seen or "kind" in edit:
                raise ApplicationValidationError("Укажи одно изменение для каждой имеющейся модификации.")
            seen.add(identifier)
            if edit.get("remove") is True and set(edit) == {"id", "remove"}:
                entry = {"id": identifier, "remove": True}
            else:
                values = {key: _text(edit, key, limit) for key, limit in _TEXT_FIELDS if key in edit}
                if not (values or owner) or "remove" in edit:
                    raise ApplicationValidationError("Укажи изменения модификации.")
                entry = {"id": identifier, **values, **owner}
        edits.append(entry)
    return edits


def _updated_values(edit):
    """Convert a validated change payload into the columns written to a modification row."""
    values = {key: edit[key] for key in ("name", "description", *OWNER_FIELDS) if key in edit}
    stat = OWNER_FIELDS[1]
    if stat in values:
        values[stat] = Decimal(values[stat])
    return values


def _project_owner(current, edit, names):
    """Resolve attribution for a reviewed craft edit while retaining legacy source notes."""
    identifier, stat = OWNER_FIELDS
    if not any(key in edit for key in OWNER_FIELDS):
        return current
    if current["modification_type"] not in CRAFT_TYPES:
        raise ApplicationValidationError("Владельца можно указать только для ремесленной техники.")
    if current.get(identifier) is None or current.get(stat) is None:
        raise ApplicationValidationError("Укажи владельца ремесленной техники и его Ниндзюцу.")
    if identifier in edit:
        name = names.get(edit[identifier])
        if name is None:
            raise ApplicationValidationError("Владелец ремесленной техники больше недоступен.")
        current["technique_owner_name"] = name
    return current


async def project_modifications(connection, item, edits):
    """Apply reviewed changes to the projected instances and resolve their new owners."""
    rows = {row["item_modification_id"]: row for row in item["modifications"] if row.get("item_modification_id")}
    additions = [row for row in item["modifications"] if not row.get("item_modification_id")]
    owners = {edit[OWNER_FIELDS[0]] for edit in edits if OWNER_FIELDS[0] in edit}
    names = {}
    if owners:
        character = db.Character
        selected = await connection.execute(
            sa.select(character.character_id, character.name).where(character.character_id.in_(owners))
        )
        names = dict(selected.tuples().all())
    for edit in edits:
        identifier = edit.get("id")
        if identifier is None:
            kind = edit["kind"]
            additions.append(
                _project_owner(
                    {
                        "modification_type": kind,
                        "properties": modification_properties(kind, None),
                        **_updated_values(edit),
                    },
                    edit,
                    names,
                )
            )
        elif identifier not in rows:
            raise ConflictError("Модификация предмета изменилась. Открой снаряжение заново.")
        elif edit.get("remove"):
            del rows[identifier]
        else:
            rows[identifier] = _project_owner({**rows[identifier], **_updated_values(edit)}, edit, names)
    item["modifications"] = [*rows.values(), *additions]


async def apply_modifications(connection, item_id, request_id, edits):
    """Apply changes only to this owned item after its reviewed projection was recorded."""
    for edit in edits:
        if (identifier := edit.get("id")) is None:
            kind = edit["kind"]
            await add(
                connection,
                db.ItemModification,
                inventory_item_id=item_id,
                source_request_id=request_id,
                modification_type=kind,
                properties=modification_properties(kind, None),
                **_updated_values(edit),
            )
            continue
        where = (
            db.ItemModification.item_modification_id == identifier,
            db.ItemModification.inventory_item_id == item_id,
        )
        if edit.get("remove"):
            await connection.execute(sa.delete(db.ItemModification).where(*where))
        else:
            await connection.execute(sa.update(db.ItemModification).where(*where).values(**_updated_values(edit)))
