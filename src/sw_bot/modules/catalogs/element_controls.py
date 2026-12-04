"""Link element control stat definitions without creating personal stat values."""

import re
from collections.abc import Mapping
from hashlib import sha256
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.database.models import Element, StatType
from sw_bot.messages import text as copy_text

BASE_CONTROL_LABELS = {
    "simple_chakra_control": copy_text("admin_contract.CHOICE_LABELS.text_43"),
    "yin_control": copy_text("display_values.text_16"),
    "yang_control": copy_text("display_values.text_17"),
    "wind_control": copy_text("element_controls.BASE_CONTROL_LABELS.text_04"),
    "lightning_control": copy_text("element_controls.BASE_CONTROL_LABELS.text_05"),
    "earth_control": copy_text("element_controls.BASE_CONTROL_LABELS.text_06"),
    "fire_control": copy_text("element_controls.BASE_CONTROL_LABELS.text_07"),
    "water_control": copy_text("element_controls.BASE_CONTROL_LABELS.text_08"),
}


async def eligible_control_stats(connection: AsyncConnection) -> list[dict[str, Any]]:
    """Offer only control definitions whose linked element still supports control."""
    rows = (
        await connection.execute(
            sa.select(StatType).where(StatType.kind == "chakra_control").order_by(StatType.name, StatType.stat_type_id)
        )
    ).mappings()
    elements = {row["element_id"]: dict(row) for row in (await connection.execute(sa.select(Element))).mappings()}
    excluded_codes = {element_control_code(row["code"]) for row in elements.values() if not _eligible(row)}
    return [
        {**dict(row), "name": control_stat_label(row) or row["name"]}
        for row in rows
        if row["code"] not in excluded_codes
        and (row["element_id"] is None or row["element_id"] in elements and _eligible(elements[row["element_id"]]))
    ]


async def required_control_id(connection: AsyncConnection, identifier=None, name=None) -> int | None:
    """Resolve an explicit control name or ID without inferring an elemental association."""
    if identifier is None and not name:
        return None
    choices = await eligible_control_stats(connection)
    if isinstance(identifier, str) and not identifier.isdigit() and name is None:
        name, identifier = identifier, None
    wanted = control_reference_name(name).casefold() if name else None
    matches = [
        row
        for row in choices
        if (identifier is None or str(row["stat_type_id"]) == str(identifier))
        and (wanted is None or wanted in {row["name"].casefold(), row["code"].casefold()})
    ]
    if len(matches) != 1:
        raise ApplicationValidationError(copy_text("catalogs.admin_storage.validate_references.text_01"))
    return matches[0]["stat_type_id"]


async def named_control_values(connection: AsyncConnection, kind: str, values: dict) -> dict:
    """Resolve named batch input before applying the catalog's typed column contract."""
    if kind != "combat" or not isinstance(values, dict) or not isinstance(values.get("fields"), dict):
        return values
    supplied = values["fields"].get("chakra_control_stat_id")
    if isinstance(supplied, str):
        return {
            **values,
            "fields": {**values["fields"], "chakra_control_stat_id": await required_control_id(connection, supplied)},
        }
    return values


def control_reference_name(value: str) -> str:
    """Accept the old control prefix while preserving an element name for resolution."""
    name = " ".join(value.split())
    stripped = re.sub(r"^контроль\s+(?:чакры\s+)?", "", name, flags=re.I)
    if stripped != name:
        if stripped.casefold() == "простой чакры":
            return "Простая чакра"
        stripped = re.sub(r"тона\b", "тон", stripped, flags=re.I)
        stripped = re.sub(r"джуина\b", "Джуин", stripped, flags=re.I)
    return stripped


def technique_control_label(values: Mapping[str, Any]) -> str | None:
    """Use the linked control or an unambiguous requirement written into a legacy description."""
    if isinstance(label := values.get("chakra_control_name"), str):
        name = control_reference_name(label)
        if any(letter.isalpha() for letter in name):
            return name
    if values.get("chakra_control_stat_id") is not None:
        return None
    matches = {
        control_reference_name(match.strip())
        for match in re.findall(
            r"(?<!\w)привязан[ао]?\s+к\s+контролю\s+(?:чакры\s+)?([^.!?;\n]+)(?=[.!?;\n]|$)",
            str(values.get("description") or ""),
            re.I,
        )
    }
    if len(matches) == 1:
        name = next(iter(matches))
        return next((label for label in BASE_CONTROL_LABELS.values() if label.casefold() == name.casefold()), None)
    return None


def control_stat_label(stat: Mapping[str, Any]) -> str | None:
    """Return plain element labels for new and historically prefixed stat names."""
    code = str(stat.get("code") or "")
    name = stat.get("name")
    if stat.get("kind") != "chakra_control" and not code.endswith("_control"):
        return None
    if name:
        return control_reference_name(str(name))
    return BASE_CONTROL_LABELS.get(code)


def _eligible(element: Mapping[str, Any]) -> bool:
    """Identify elements with a distinct chakra-control stat, excluding visual and special abilities."""
    return (
        element.get("is_active", True)
        and element.get("has_chakra_control", True)
        and not element.get("is_dojutsu", False)
        and element["code"] != "sakon_ukon"
    )


def element_control_code(code: str) -> str:
    """Keep a deterministic control code within the stat catalog's 64-character limit."""
    base = code if len(code) <= 56 else f"{code[:43]}_{sha256(code.encode('utf-8')).hexdigest()[:12]}"
    return f"{base}_control"


async def sync_element_control(connection: AsyncConnection, element: Mapping[str, Any]) -> int | None:
    """Reuse an element's stable stat identity and leave disabled definitions in history."""
    if not _eligible(element):
        return None
    stat = (
        (await connection.execute(sa.select(StatType).where(StatType.element_id == element["element_id"])))
        .mappings()
        .one_or_none()
    )
    if stat is None:
        stat = (
            (
                await connection.execute(
                    sa.select(StatType).where(StatType.code == element_control_code(element["code"]))
                )
            )
            .mappings()
            .one_or_none()
        )
    values = {"name": element["name"], "kind": "chakra_control", "element_id": element["element_id"]}
    if stat is not None:
        if stat["element_id"] not in (None, element["element_id"]):
            raise ValueError(copy_text("catalogs.element_controls.sync_element_control.text_01"))
        await connection.execute(
            sa.update(StatType).where(StatType.stat_type_id == stat["stat_type_id"]).values(**values)
        )
        return stat["stat_type_id"]
    sort_order = (
        await connection.execute(sa.select(sa.func.coalesce(sa.func.max(StatType.sort_order), 0)))
    ).scalar_one()
    return (
        await connection.execute(
            sa.insert(StatType)
            .values(code=element_control_code(element["code"]), sort_order=sort_order + 10, **values)
            .returning(StatType.stat_type_id)
        )
    ).scalar_one()


async def sync_element_controls(connection: AsyncConnection) -> dict[str, list[dict[str, Any]]]:
    """Synchronize active definitions and report retained disabled control history."""
    report = {"linked": [], "issues": []}
    elements = (await connection.execute(sa.select(Element).order_by(Element.element_id))).mappings().all()
    for element in elements:
        stat_id = await sync_element_control(connection, element)
        if stat_id is not None:
            report["linked"].append({"element_id": element["element_id"], "stat_type_id": stat_id})
            continue
        retained = (
            (
                await connection.execute(
                    sa.select(StatType.stat_type_id).where(
                        sa.or_(
                            StatType.element_id == element["element_id"],
                            StatType.code == element_control_code(element["code"]),
                        )
                    )
                )
            )
            .scalars()
            .all()
        )
        for retained_id in retained:
            report["issues"].append(
                {
                    "code": "disabled_element_control_retained",
                    "element_id": element["element_id"],
                    "stat_type_id": retained_id,
                    "message": copy_text("catalogs.element_controls.sync_element_controls.text_01"),
                }
            )
    return report
