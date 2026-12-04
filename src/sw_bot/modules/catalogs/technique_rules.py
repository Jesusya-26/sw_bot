"""Shared rank costs, upkeep eligibility, and optional attack speed values."""

import re
from collections.abc import Mapping
from decimal import ROUND_CEILING, Decimal, InvalidOperation
from typing import Any

from sw_bot.messages import text as copy_text

from .technique_taxonomy import validate_classification

ACTIVATION_COSTS = {"E": 5, "D": 7, "C": 8, "B": 10, "A": 15, "S": 20}
AUTOMATIC_MAINTENANCE_SUBTYPES = frozenset({"mode", "concealment", "sensory"})
ATTACK_SPEED_LABELS = {
    "low": copy_text("technique_rules.ATTACK_SPEED_LABELS.text_01"),
    "medium": copy_text("technique_rules.ATTACK_SPEED_LABELS.text_02"),
    "fast": copy_text("technique_rules.ATTACK_SPEED_LABELS.text_03"),
    "superfast": copy_text("technique_rules.ATTACK_SPEED_LABELS.text_04"),
}


def normalize_attack_speed(value: Any) -> Any:
    """Accept stored codes or exact Russian speed labels without inferring a speed."""
    if not isinstance(value, str):
        return value
    key = " ".join(value.strip().casefold().replace("ё", "е").split())
    aliases = {label.casefold(): code for code, label in ATTACK_SPEED_LABELS.items()}
    return aliases.get(key, key)


def explicit_attack_speed(description: str | None) -> str | None:
    """Read an explicit speed field without inferring classification or movement speed."""
    values = {
        normalize_attack_speed(match.group(1))
        for match in re.finditer(r"(?<!\w)скорость\s*:\s*([^;\n.]+)", description or "", re.I)
    }
    if len(values) == 1:
        value = next(iter(values))
        if value in ATTACK_SPEED_LABELS:
            return value
    return None


def normalize_combat_values(values: Mapping[str, Any]) -> dict[str, Any]:
    """Apply rank costs unless an activation override was recorded; retain manual upkeep."""
    result = dict(values)
    validate_classification(result.get("technique_type"), result.get("technique_subtype"))
    enabled = result.get("maintenance_enabled")
    if enabled is not None and not isinstance(enabled, bool):
        raise ValueError(copy_text("catalogs.technique_rules.normalize_combat_values.text_01"))
    result["maintenance_enabled"] = enabled is True
    speed = normalize_attack_speed(result.get("attack_speed"))
    if speed is not None:
        if not isinstance(speed, str) or speed not in ATTACK_SPEED_LABELS:
            raise ValueError(copy_text("catalogs.technique_rules.normalize_combat_values.text_02"))
        if result.get("technique_type") != "attack":
            raise ValueError(copy_text("catalogs.technique_rules.normalize_combat_values.text_03"))
    result["attack_speed"] = speed
    rank = result.get("rank")
    activation = ACTIVATION_COSTS.get(rank) if isinstance(rank, str) else None
    custom_activation = result.get("activation_cost_override")
    if custom_activation is not None:
        try:
            numeric = Decimal(str(custom_activation))
        except InvalidOperation as exc:
            raise ValueError(copy_text("catalogs.technique_rules.normalize_combat_values.text_04")) from exc
        if isinstance(custom_activation, bool) or not numeric.is_finite() or numeric < 0:
            raise ValueError(copy_text("catalogs.technique_rules.normalize_combat_values.text_04"))
        activation = numeric
        result["activation_cost_override"] = numeric
    maintenance = result.get("technique_subtype") in AUTOMATIC_MAINTENANCE_SUBTYPES or enabled is True
    result["activation_chakra_cost"] = activation
    override = result.get("maintenance_cost_override", result.get("maintenance_chakra_cost"))
    result["maintenance_cost_override"] = override
    result["maintenance_chakra_cost"] = (
        override
        if override is not None
        else (
            (Decimal(str(activation)) / 2).to_integral_value(rounding=ROUND_CEILING)
            if activation is not None and maintenance
            else None
        )
    )
    return result
