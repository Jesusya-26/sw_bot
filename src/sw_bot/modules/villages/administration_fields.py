"""Allowlisted native fields and strict validation shared by preview and save."""

import hashlib
import json
from datetime import date, datetime
from typing import NoReturn

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.messages import text as copy_text
from sw_bot.modules.world_map.buildings import normalize_placement

SECTIONS = frozenset({"profile", "buildings", "teams", "documents", "organizations", "awareness", "treasury"})
FIELDS = {
    "profile": {
        "name": "required128",
        "full_name": "text256",
        "description": "body",
        "leader_name": "text256",
        "status": "village_status",
        "base_farms": "count",
        "base_mines": "count",
    },
    "buildings": {
        "name": "required256",
        "description": "body",
        "building_type_id": "id",
        "effect": "body",
        "map_x": "coordinate",
        "map_y": "coordinate",
        "map_placement": "atlas_placement",
        "status": "building_status",
        "members": "members",
    },
    "teams": {
        "name": "required256",
        "description": "body",
        "specialization": "text256",
        "status": "team_status",
        "members": "members",
    },
    "documents": {
        "title": "required256",
        "body": "body",
        "kind": "document_kind",
        "is_private": "bool",
        "delete": "bool",
    },
    "organizations": {
        "title": "required256",
        "body": "body",
        "is_private": "bool",
        "members": "members",
        "delete": "bool",
    },
    "awareness": {"target_village_id": "id", "value": "awareness"},
    "treasury": {"amount_ryo": "amount", "description": "required20000"},
}
ENUMS = {
    "village_status": {"active", "inactive", "archived"},
    "building_status": {"planned", "under_construction", "active", "damaged", "closed", "archived"},
    "team_status": {"active", "disbanded"},
    "document_kind": {"document", "note"},
}
_INTEGER_RANGES = {
    "count": (0, 2**31 - 1, True),
    "coordinate": (1, 2**31 - 1, True),
    "awareness": (0, 10, False),
    "amount": (-(2**63) + 1, 2**63 - 1, False),
}
FIELD_LABELS = {
    "name": copy_text("presentation.render_request.text_07"),
    "full_name": copy_text("village_management_fields.text_09"),
    "description": copy_text("village_management_fields.text_10"),
    "leader_name": copy_text("administration_fields.FIELD_LABELS.text_04"),
    "status": copy_text("presentation.text_84"),
    "base_farms": copy_text("administration_fields.FIELD_LABELS.text_06"),
    "base_mines": copy_text("administration_fields.FIELD_LABELS.text_07"),
    "building_type_id": copy_text("administration_fields.FIELD_LABELS.text_08"),
    "effect": copy_text("style.text_12"),
    "map_x": copy_text("administration_fields.FIELD_LABELS.text_10"),
    "map_y": copy_text("administration_fields.FIELD_LABELS.text_11"),
    "specialization": copy_text("presentation._personal_sealing.text_06"),
    "title": copy_text("administration_fields.FIELD_LABELS.text_13"),
    "body": copy_text("administration_fields.FIELD_LABELS.text_14"),
    "kind": copy_text("administration_fields.FIELD_LABELS.text_15"),
    "is_private": copy_text("administration_fields.FIELD_LABELS.text_16"),
    "delete": copy_text("administration_fields.FIELD_LABELS.text_17"),
    "members": copy_text("village_view.render_entry_body.text_05"),
    "character_id": copy_text("form_common.text_17"),
    "role": copy_text("administration_fields.FIELD_LABELS.text_20"),
    "target_village_id": copy_text("administration_fields.FIELD_LABELS.text_21"),
    "value": copy_text("village_view.text_08"),
    "amount_ryo": copy_text("administration_fields.FIELD_LABELS.text_23"),
    "budget_ryo": copy_text("administration_fields.FIELD_LABELS.text_24"),
    "village_id": copy_text("dossier_view._overview.text_02"),
    "entry_id": copy_text("review_checks._subject.text_04"),
    "telegram_id": copy_text("presentation._personal_sealing.text_03"),
    "reason": copy_text("village_management._editor.text_04"),
    "submission_key": copy_text("administration_fields.FIELD_LABELS.text_29"),
    "cursor": copy_text("administration_fields.FIELD_LABELS.text_30"),
    "limit": copy_text("administration_fields.FIELD_LABELS.text_31"),
}


def invalid(message) -> NoReturn:
    """Raise a public validation error for a village editor field."""
    raise ApplicationValidationError(message)


def integer(value, field, *, minimum=0, maximum=2**63 - 1):
    """Require a whole number in the given range and reject boolean values."""
    if not isinstance(value, int) or isinstance(value, bool) or not minimum <= value <= maximum:
        invalid(f"{FIELD_LABELS.get(field, 'Поле')}: требуется целое число от {minimum} до {maximum}.")
    return value


def text(value, field, limit, *, required=False):
    """Validate text length and reject NUL characters; trim required text."""
    if value is None and not required:
        return None
    if not isinstance(value, str) or "\x00" in value or len(value) > limit or required and not value.strip():
        invalid(f"{FIELD_LABELS.get(field, 'Поле')}: требуется текст длиной до {limit} символов.")
    return value.strip() if required else value


def _normalize_members(value):
    """Validate unique character IDs and sort roster entries for stable previews."""
    if not isinstance(value, list) or len(value) > 500:
        invalid("Состав должен содержать до 500 зарегистрированных персонажей.")
    members = []
    for member in value:
        if not isinstance(member, dict) or set(member) - {"character_id", "role"}:
            invalid("Некорректный участник состава.")
        character_id = integer(member.get("character_id"), "character_id", minimum=1)
        members.append({"character_id": character_id, "role": text(member.get("role"), "role", 128)})
    if len({member["character_id"] for member in members}) != len(members):
        invalid("Персонаж не может повторяться в составе.")
    return sorted(members, key=lambda member: member["character_id"])


def _normalize_field(kind, field, value):
    """Apply the rules for one declared editor field type."""
    if kind in ENUMS:
        if not isinstance(value, str) or value not in ENUMS[kind]:
            invalid(f"{FIELD_LABELS.get(field, 'Поле')}: неизвестное значение.")
    elif kind == "bool":
        if not isinstance(value, bool):
            invalid(f"{FIELD_LABELS.get(field, 'Поле')}: требуется логическое значение.")
    elif kind in {"id", "optional_id"}:
        if value is not None or kind == "id":
            integer(value, field, minimum=1)
    elif kind in _INTEGER_RANGES:
        minimum, maximum, optional = _INTEGER_RANGES[kind]
        if value is not None or not optional:
            integer(value, field, minimum=minimum, maximum=maximum)
        if kind == "amount" and value == 0:
            invalid("Изменение казны должно быть ненулевым.")
    elif kind == "members":
        return _normalize_members(value)
    elif kind == "atlas_placement":
        return normalize_placement(value)
    else:
        limit = 20000 if kind == "body" else int(kind.removeprefix("required").removeprefix("text"))
        return text(value, field, limit, required=kind.startswith("required"))
    return value


def validate_patch(section, values):
    """Validate editable fields and return canonical values suitable for comparison and storage."""
    if section not in SECTIONS:
        invalid("Неизвестный раздел деревни.")
    if not isinstance(values, dict) or not values or any(key not in FIELDS[section] for key in values):
        invalid("Переданы неизвестные или недоступные поля.")
    result = {field: _normalize_field(FIELDS[section][field], field, value) for field, value in values.items()}
    if result.get("delete") and len(result) != 1:
        invalid("Удаление нельзя совмещать с редактированием полей.")
    return result


def digest(value):
    """Hash an editor snapshot deterministically to detect concurrent record changes."""

    def serialize(item):
        """Encode timestamps and dates in ISO format for snapshot hashing."""
        if isinstance(item, (datetime, date)):
            return item.isoformat()
        raise TypeError(type(item).__name__)

    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=serialize).encode("utf-8")
    ).hexdigest()
