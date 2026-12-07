"""JSON field contracts used by the offline catalog preparation stage."""

import math

from sw_bot.modules.catalogs.equipment_stats import validate_equipped_stat_modifiers
from sw_bot.modules.inventory.equipment import GROUP_LABELS

ITEM_FIELDS = {
    "category",
    "weight",
    "price_ryo",
    "pack_size",
    "is_stackable",
    "is_wearable",
    "equipment_group",
    "is_container",
    "capacity",
    "weapon_class",
    "projectiles_per_unit",
    "sealing_size_class",
    "is_artifact",
    "description",
    "equipped_stat_modifiers",
}
SOCIAL_FIELDS = {"category", "is_basic", "description"}
CONTAINER_FIELDS = {
    "storage_kind",
    "capacity_unit",
    "capacity_mode",
    "projectiles_are_unbounded",
    "compartment_count",
    "paper_grade",
    "allows_items",
    "allows_artifacts",
    "allows_characters",
    "allows_remains",
    "allows_techniques",
    "supports_stasis",
    "is_prepared",
    "max_technique_rank",
    "technique_specialization",
    "can_cut",
    "max_occupants",
    "rule_code",
}
COMPONENT_FIELDS = {
    "component_kind",
    "slot_cost",
    "units_per_installation",
    "mount_scope",
    "material_code",
    "armor_points",
    "agility",
    "melee_actions",
    "agility_bonus",
    "melee_actions_bonus",
    "max_per_puppet",
    "requires_matching_body_material",
    "projectile_speed",
    "immobilizes_when_deployed",
}

POSITIVE = {
    "pack_size",
    "capacity",
    "projectiles_per_unit",
    "compartment_count",
    "slot_cost",
    "units_per_installation",
    "agility",
    "melee_actions",
    "max_per_puppet",
    "max_occupants",
}
INTEGER = {
    "price_ryo",
    "compartment_count",
    "slot_cost",
    "agility",
    "melee_actions",
    "agility_bonus",
    "melee_actions_bonus",
    "max_per_puppet",
    "max_occupants",
}
NUMERIC = POSITIVE | INTEGER | {"weight", "weapon_class", "armor_points", "projectile_speed"}
NONNULL = {
    "is_container",
    "is_basic",
    "storage_kind",
    "capacity_unit",
    "capacity_mode",
    "compartment_count",
    "component_kind",
    "slot_cost",
    "units_per_installation",
    "mount_scope",
    "requires_matching_body_material",
    "supports_stasis",
    "is_prepared",
    "projectiles_are_unbounded",
    "immobilizes_when_deployed",
}
ENUMS = {
    "equipment_group": set(GROUP_LABELS),
    "storage_kind": {"physical", "sealing"},
    "capacity_unit": {"weight", "projectile"},
    "capacity_mode": {"bounded", "unbounded"},
    "paper_grade": {"sheet", "medium", "large"},
    "max_technique_rank": {"E", "D", "C", "B", "A", "S"},
    "technique_specialization": {"attack", "defense", "medical", "sensory"},
    "component_kind": {"body", "mobility", "mobility_upgrade", "mechanism", "chakra_core", "extra_limb", "other"},
    "mount_scope": {"any", "body", "limb"},
    "sealing_size_class": {"small", "regular", "large", "huge"},
}


def field_value_is_valid(kind: str, field: str, value) -> bool:
    """Check primitive JSON values without guessing defaults or coercing strings."""
    if value is None:
        return field not in NONNULL and not field.startswith("allows_")
    if field == "equipped_stat_modifiers":
        return _valid_equipment_modifiers(value)
    choices = ENUMS.get(field)
    if field == "category":
        choices = (
            {"attack", "defense", "tactical", "flexible"}
            if kind == "social_technique"
            else {
                "weapon",
                "ammo",
                "armor",
                "clothing",
                "medicine",
                "tool",
                "container",
                "scroll",
                "fuinjutsu",
                "materials",
                "other",
            }
        )
    if choices is not None:
        return isinstance(value, str) and value in choices
    if field.startswith(("is_", "allows_", "supports_", "requires_", "immobilizes_")) or field in {
        "can_cut",
        "projectiles_are_unbounded",
    }:
        return isinstance(value, bool)
    if field in NUMERIC:
        valid_type = isinstance(value, int) if field in INTEGER else isinstance(value, (int, float))
        valid_type = valid_type and not isinstance(value, bool)
        return valid_type and math.isfinite(value) and (value > 0 if field in POSITIVE else value >= 0)
    return isinstance(value, str) and (field == "description" or len(value) <= 64)


def _valid_equipment_modifiers(value):
    """Use the equipment contract to validate structured stat modifiers."""
    try:
        validate_equipped_stat_modifiers(value)
    except ValueError:
        return False
    return True
