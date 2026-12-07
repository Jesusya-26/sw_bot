"""Parse a named item card and instance additions without exposing JSON to moderators."""

from copy import deepcopy

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.admin_contract import field_specs
from sw_bot.modules.dossiers.editing import STAT_LABELS
from sw_bot.modules.dossiers.parser import _technique_reference
from sw_bot.modules.inventory.equipment import GROUP_LABELS
from sw_bot.modules.inventory.rules import modification_properties

ALIASES = {
    "вес": "fields.weight",
    "вид": "fields.catalog_kind",
    "можно надевать": "fields.is_wearable",
    "группа": "fields.equipment_group",
    "контейнер": "fields.is_container",
    "хранение": "container_profile.storage_kind",
    "размер носителя": "container_profile.paper_grade",
    "предел техники": "container_profile.max_technique_rank",
    "специализация": "container_profile.technique_specialization",
    "стазис": "container_profile.supports_stasis",
    "готовые печати": "container_profile.is_prepared",
    "отсеков": "container_profile.compartment_count",
    "цена": "fields.price_ryo",
    "ко": "fields.weapon_class",
    "оп": "fields.armor_points",
}
ENUM_LABELS = {
    "category": {
        "оружие": "weapon",
        "боеприпасы": "ammo",
        "броня": "armor",
        "одежда": "clothing",
        "инструмент": "tool",
        "контейнер": "container",
        "свиток": "scroll",
        "медицина": "medicine",
        "фуиндзюцу": "fuinjutsu",
        "материалы": "materials",
        "другое": "other",
    },
    "catalog_kind": {"уникальный": "unique", "спецзаказ": "special_order"},
    "storage_kind": {"физическое": "physical", "запечатывание": "sealing"},
    "paper_grade": {"лист": "sheet", "средний": "medium", "большой": "large"},
    "equipment_group": {label.casefold(): code for code, label in GROUP_LABELS.items()},
}
ALLOWS = {
    "снаряжение": "allows_items",
    "артефакты": "allows_artifacts",
    "тела": "allows_remains",
    "персонажи": "allows_characters",
    "техники": "allows_techniques",
}
NONE = {"нет", "—", "не указано", "неизвестно"}


def _error(line, reason):
    """Raise a validation error using the item definition form's public wording."""
    return ApplicationValidationError(copy_text("item_proposal.bad_line", line=line, reason=reason))


def _value(spec, value):
    """Convert a source field to its supported item definition representation."""
    if value.casefold() in NONE:
        return None
    if spec["type"] == "boolean":
        if value.casefold() not in {"да", "нет"}:
            raise ValueError("нужно «да» или «нет»")
        return value.casefold() == "да"
    if spec["type"] == "integer":
        return int(value)
    if spec["type"] == "decimal":
        return value.replace(",", ".")
    choices = {option["label"].casefold(): option["value"] for option in spec["choices"]}
    choices.update(ENUM_LABELS.get(spec["path"].split(".")[-1], {}))
    if choices:
        value = choices.get(value.casefold(), value)
        if value not in choices.values():
            raise ValueError("неизвестный вариант")
    return value


def parse_item_definition(text):
    """Keep all explicit fields, reject typos, and leave final mechanics to the contract."""
    specs = {spec["path"]: spec for spec in field_specs("item")}
    names = {spec["label"].casefold(): path for path, spec in specs.items()}
    names.update(ALIASES)
    values, profile, used = {}, {}, set()
    special = {}
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        label, separator, raw = line.partition(":")
        label, raw = label.strip().casefold(), raw.strip()
        if not separator or not raw or label in used:
            raise _error(number, "поле пустое или повторяется")
        used.add(label)
        if label in {"эффект", "разрешено", "бонусы экипировки"}:
            special[label] = raw
            continue
        path = names.get(label)
        if path is None or path.endswith(
            ("owner_user_id", "base_template_id", "modifier_template_id", "code", "is_active")
        ):
            raise _error(number, "неизвестное поле")
        group, key = path.split(".")
        if group == "puppet_component_profile":
            profile_group = values.setdefault("puppet_component_profile", {})
        else:
            profile_group = profile if group == "container_profile" else values
        if key in profile_group:
            raise _error(number, "поле уже указано")
        profile_group[key] = _row_value(specs[path], raw, number)
    _finish_definition(values, profile, special)
    return values


def _row_value(spec, raw, number):
    """Convert a field while preserving the original row on error."""
    try:
        return {"да": True, "нет": False}[raw.casefold()] if spec["type"] == "boolean" else _value(spec, raw)
    except (KeyError, ValueError) as exc:
        raise _error(number, "неверное значение") from exc


def _finish_definition(values, profile, special):
    """Apply the effect and container rules after the individual fields are parsed."""
    if "эффект" not in special:
        raise _error(1, "укажите эффект, либо «Эффект: нет»")
    if special["эффект"].casefold() not in NONE:
        values["description"] = (values.get("description") or "") + "\nЭффект: " + special["эффект"]
    if profile or values.get("is_container"):
        if "разрешено" not in special:
            raise _error(1, "для контейнера укажите разрешённое содержимое")
        profile.update({field: False for field in ALLOWS.values()})
        for entry in special["разрешено"].split(","):
            if entry.strip().casefold() not in ALLOWS:
                raise _error(1, "неизвестный вид содержимого")
            profile[ALLOWS[entry.strip().casefold()]] = True
        values["container_profile"] = profile
    if "бонусы экипировки" in special:
        # Named stats are resolved against the catalog in the form handler.
        values["equipped_stat_modifiers"] = special["бонусы экипировки"]


def parse_item_improvements(text):
    """Replace explicit additions while keeping payload and sealing operation distinct."""
    modifications, filling, notes = [], None, []
    if text.strip().casefold() in NONE:
        return {"modifications": [], "sealed_technique": None}
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        kind, separator, body = line.partition(":")
        parts = [value.strip() for value in body.split("|")]
        if not separator or any(not part for part in parts):
            raise _error(number, "проверьте формат улучшения")
        kind = kind.strip().casefold()
        if kind == "ремесленная" and len(parts) == 3:
            modifications.append(
                {
                    "name": parts[0],
                    "modification_type": "craft",
                    "author": parts[1],
                    "description": parts[2],
                    "properties": modification_properties("craft", {"technique_owner_label": parts[1]}),
                }
            )
        elif kind == "запечатанная" and len(parts) == 4 and filling is None:
            filling = {
                "technique": _technique_reference(parts[0]),
                "sealing_technique": _technique_reference(parts[3]),
                "sealed_by": parts[2],
            }
            modifications.append(
                {
                    "name": parts[0],
                    "modification_type": "seal",
                    "author": parts[2],
                    "description": parts[0],
                    "properties": {"technique_owner_label": parts[1]},
                }
            )
            notes.append("Владелец техники: " + parts[1])
        elif kind == "модификация" and len(parts) == 4:
            code = {"яд": "poison", "ремесло": "custom", "зачарование": "enchantment", "другое": "other"}.get(
                parts[0].casefold()
            )
            if code is None:
                raise _error(number, "неизвестный вид модификации")
            modifications.append(
                {
                    "name": parts[1],
                    "modification_type": code,
                    "author": None if parts[3].casefold() in NONE else parts[3],
                    "description": parts[2],
                    "properties": {},
                }
            )
        else:
            raise _error(number, "проверьте формат улучшения")
    if filling is not None and any(row["modification_type"] == "craft" for row in modifications):
        raise _error(1, "нельзя совмещать ремесленную и запечатанную техники")
    result = {"modifications": modifications, "sealed_technique": filling}
    if notes:
        result["owner_note"] = "\n".join(notes)
    return deepcopy(result)


def definition_details(metadata):
    """Present every supplied property with the catalog editor's Russian labels."""
    specs = {spec["path"]: spec for spec in field_specs("item")}
    lines = []

    def append(values, prefix):
        """Store a parsed instance modification in the current item input."""
        for key, value in values.items():
            if (
                key
                in {
                    "name",
                    "description",
                    "catalog_kind",
                    "category",
                    "weight",
                    "is_wearable",
                    "is_container",
                    "capacity",
                }
                and prefix == "fields"
            ):
                continue
            if key in {"container_profile", "puppet_component_profile"}:
                append(value, key)
                continue
            spec = specs.get(f"{prefix}.{key}")
            if spec is None:
                continue
            if key == "equipped_stat_modifiers":
                value = (
                    ", ".join(f"{STAT_LABELS.get(code, code)} {amount:+d}" for code, amount in (value or {}).items())
                    or "нет"
                )
            elif isinstance(value, bool):
                value = "да" if value else "нет"
            else:
                value = next((choice["label"] for choice in spec["choices"] if choice["value"] == value), value)
            lines.append(f"{spec['label']}: {value if value is not None else '—'}")

    append(metadata, "fields")
    return "\n".join(lines)
