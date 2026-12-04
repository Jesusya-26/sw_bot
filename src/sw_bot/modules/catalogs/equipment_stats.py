"""Validated passive equipment bonuses and their plain-text catalog editor."""

import re
import unicodedata

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.database import models as db
from sw_bot.messages import text as copy_text

_STAT_CODE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_INTEGER = re.compile(r"[+-]?\d+\Z")


def validate_equipped_stat_modifiers(value):
    """Preserve explicit inheritance while rejecting malformed signed stat maps."""
    if value is None:
        return None
    if not isinstance(value, dict) or len(value) > 64:
        raise ValueError(copy_text("catalogs.equipment_stats.validate_equipped_stat_modifiers.text_01"))
    for code, modifier in value.items():
        if not isinstance(code, str) or not _STAT_CODE.fullmatch(code):
            raise ValueError(copy_text("catalogs.equipment_stats.validate_equipped_stat_modifiers.text_02"))
        if type(modifier) is not int or not -(2**31) <= modifier < 2**31:  # pylint: disable=unidiomatic-typecheck
            raise ValueError(copy_text("catalogs.equipment_stats.validate_equipped_stat_modifiers.text_03"))
    return dict(value)


async def validate_equipped_stat_references(connection, modifiers):
    """Apply the same real-stat check to catalog editors and initial offline imports."""
    if not modifiers:
        return
    known = set(
        (await connection.execute(sa.select(db.StatType.code).where(db.StatType.code.in_(modifiers)))).scalars()
    )
    if modifiers.keys() - known:
        raise ApplicationValidationError(
            copy_text("catalogs.equipment_stats.validate_equipped_stat_references.text_01")
        )


def _name(value):
    """Normalize stat names for exact resolution of worn-equipment modifiers."""
    return unicodedata.normalize("NFKC", value).strip().casefold().replace("ё", "е")


def parse_equipped_stat_modifiers(text, choices):
    """Resolve named stats from one signed modifier per line without guessing names."""
    if _name(text) == "нет":
        return {}
    names = {}
    for choice in choices:
        for name in (choice["value"], choice["label"]):
            names.setdefault(_name(name), set()).add(choice["value"])
    values = {}
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        name, separator, amount = line.rpartition(":")
        matches = names.get(_name(name), set())
        if not separator or len(matches) != 1 or not _INTEGER.fullmatch(amount.strip()):
            raise ValueError(copy_text("catalogs.equipment_stats.parse_equipped_stat_modifiers.text_01", number=number))
        code = next(iter(matches))
        if code in values:
            raise ValueError(copy_text("catalogs.equipment_stats.parse_equipped_stat_modifiers.text_02", number=number))
        values[code] = int(amount.strip())
    if not values:
        raise ValueError(copy_text("catalogs.equipment_stats.parse_equipped_stat_modifiers.text_03"))
    return validate_equipped_stat_modifiers(values)


def format_equipped_stat_modifiers(value, choices):
    """Show catalog names and signed bonuses without exposing their JSON storage."""
    if value is None:
        return "По базовому предмету"
    if not value:
        return "Нет бонусов"
    names = {choice["value"]: choice["label"] for choice in choices}
    return "\n".join(f"{names.get(code, code)}: {amount:+d}" for code, amount in value.items())
