"""Exact JSON primitives for reviewed catalog-backed instance operations."""

import re
from decimal import Decimal

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.messages import text as copy_text
from sw_bot.modules.economy.effect_handlers.validation import decimal_value, positive_id, require_action
from sw_bot.modules.inventory.modification_changes import normalize_modifications

CHANGE_FIELDS = frozenset(
    {
        "item_template_id",
        "quantity",
        "parent_item_id",
        "placement_kind",
        "compartment_index",
        "location",
        "equipment_slot",
        "condition",
        "durability",
        "is_deployed",
        "technique_id",
        "sealing_technique_id",
        "technique_owner_character_id",
        "technique_owner_ninjutsu",
        "sealed_by_character_id",
        "sealed_by_ninjutsu",
        "modifications",
    }
)
PLACEMENT_FIELDS = frozenset({"parent_item_id", "placement_kind", "compartment_index", "location", "equipment_slot"})
ATTRIBUTION_FIELDS = frozenset(
    {"technique_owner_character_id", "technique_owner_ninjutsu", "sealed_by_character_id", "sealed_by_ninjutsu"}
)


def quantity_value(value):
    """Require decimal strings instead of silently rounding transport numbers."""
    if not isinstance(value, str):
        raise ApplicationValidationError(copy_text("inventory.changes_contract.quantity_value.text_01"))
    result = decimal_value(value, nonzero=True)
    if Decimal(result) <= 0:
        raise ApplicationValidationError(copy_text("characters.batch_commands._quantity.text_02"))
    return result


def normalize_inventory(effect):
    """Reject definitions and untyped properties at the inventory boundary."""
    if not isinstance(effect.get("action"), str):
        raise ApplicationValidationError(copy_text("inventory.changes_contract.normalize_inventory.text_01"))
    require_action(effect, {"add", "update", "remove"}, "Неизвестное действие со снаряжением.")
    changes = _normalize_changes(effect.get("changes", {}))
    if effect.get("quantity") is not None:
        effect["quantity"] = quantity_value(effect["quantity"])
    if effect["action"] == "add":
        _normalize_add(effect, changes)
    else:
        _normalize_existing(effect, changes)
    effect["changes"] = changes
    return effect


def _normalize_changes(changes):
    """Validate the update field whitelist and serialize normalized replacement values."""
    if not isinstance(changes, dict) or set(changes) - CHANGE_FIELDS:
        raise ApplicationValidationError(copy_text("inventory.changes_contract._normalize_changes.text_01"))
    changes = dict(changes)
    if "modifications" in changes:
        changes["modifications"] = normalize_modifications(changes["modifications"])
    _validate_change_identifiers(changes)
    _validate_change_placement(changes)
    for field in ATTRIBUTION_FIELDS:
        if field not in changes or changes[field] is None:
            continue
        if field.endswith("_character_id"):
            positive_id(changes[field])
        else:
            value = changes[field]
            if not isinstance(value, str):
                raise ApplicationValidationError(copy_text("inventory.changes_contract._normalize_changes.text_02"))
            number = Decimal(decimal_value(value))
            if number < 0 or number >= 10_000_000 or number.as_tuple().exponent < -3:
                raise ApplicationValidationError(copy_text("inventory.changes_contract._normalize_changes.text_03"))
    if changes.get("durability") is not None:
        value = changes["durability"]
        if not isinstance(value, str):
            raise ApplicationValidationError(copy_text("inventory.changes_contract._normalize_changes.text_04"))
        value = decimal_value(value)
        if not 0 <= Decimal(value) <= 100 or Decimal(value).as_tuple().exponent < -2:
            raise ApplicationValidationError(copy_text("inventory.changes_contract._normalize_changes.text_05"))
        changes["durability"] = value
    if "quantity" in changes:
        changes["quantity"] = quantity_value(changes["quantity"])
    return changes


def _validate_change_identifiers(changes):
    """Validate optional replacement, container and sealing reference identifiers."""
    for field in ("item_template_id", "parent_item_id", "compartment_index", "technique_id", "sealing_technique_id"):
        if field in changes and changes[field] is not None:
            positive_id(changes[field])
            if field == "compartment_index" and changes[field] > 2**31 - 1:
                raise ApplicationValidationError(
                    copy_text("inventory.changes_contract._validate_change_identifiers.text_01")
                )
        elif field in changes and field in {"item_template_id", "technique_id", "sealing_technique_id"}:
            raise ApplicationValidationError(
                copy_text("inventory.changes_contract._validate_change_identifiers.text_02")
            )


def _validate_change_placement(changes):
    """Reject unsupported placement modes, locations and equipment slots."""
    for field, allowed in (
        ("location", {"carried", "equipped", "storage", None}),
        ("placement_kind", {"stored", "mounted", "sealed"}),
        ("condition", {"new", "good", "worn", "damaged", "broken", None}),
    ):
        if field in changes and (not isinstance(changes[field], (str, type(None))) or changes[field] not in allowed):
            raise ApplicationValidationError(copy_text("inventory.changes_contract._validate_change_placement.text_01"))
    if "is_deployed" in changes and not isinstance(changes["is_deployed"], bool):
        raise ApplicationValidationError(copy_text("inventory.changes_contract._validate_change_placement.text_02"))
    if "equipment_slot" in changes:
        slot = changes["equipment_slot"]
        if slot is not None and (not isinstance(slot, str) or not slot.strip() or len(slot) > 64):
            raise ApplicationValidationError(copy_text("inventory.changes_contract._validate_change_placement.text_03"))


def _normalize_add(effect, changes):
    """Validate a catalog addition and the quantity and destination of the resulting item."""
    positive_id(effect.get("item_template_id"))
    if (
        effect.get("inventory_item_id") is not None
        or "technique_id" in changes
        or "sealing_technique_id" in changes
        or "modifications" in changes
        or ATTRIBUTION_FIELDS.intersection(changes)
    ):
        raise ApplicationValidationError(copy_text("inventory.changes_contract._normalize_add.text_01"))
    if "item_template_id" in changes or "quantity" in changes:
        raise ApplicationValidationError(copy_text("inventory.changes_contract._normalize_add.text_02"))
    if effect.get("quantity") is None:
        effect["quantity"] = "1"
    if effect.get("expected_state") is not None and (
        not isinstance(effect["expected_state"], str) or re.fullmatch(r"[0-9a-f]{64}", effect["expected_state"]) is None
    ):
        raise ApplicationValidationError(copy_text("inventory.changes_contract._normalize_add.text_03"))


def _normalize_existing(effect, changes):
    """Validate a concrete item command and its expected inventory revision."""
    positive_id(effect.get("inventory_item_id"))
    token = effect.get("expected_state")
    if not isinstance(token, str) or re.fullmatch(r"[0-9a-f]{64}", token) is None:
        raise ApplicationValidationError(copy_text("inventory.changes_contract._normalize_existing.text_01"))
    if effect["action"] == "remove" and (changes or effect.get("item_template_id") is not None):
        raise ApplicationValidationError(copy_text("inventory.changes_contract._normalize_existing.text_02"))
    if effect["action"] == "update":
        for field in ("item_template_id", "quantity"):
            if effect.get(field) is not None and field in changes:
                raise ApplicationValidationError(copy_text("inventory.changes_contract._normalize_existing.text_03"))
        if not changes and all(effect.get(field) is None for field in ("item_template_id", "quantity")):
            raise ApplicationValidationError(copy_text("inventory.changes_contract._normalize_existing.text_04"))
