# pylint: disable=too-few-public-methods
"""Shared PostgreSQL schemas, enum types, and column helpers for ORM entities."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

SCHEMA_AUTH = "auth"
SCHEMA_CORE = "shinobi"
SCHEMA_INVENTORY = "inventory"
SCHEMA_VILLAGES = "villages"
SCHEMA_WORKFLOW = "workflow"

# Python modules may group models by concern even when their tables share a DB schema.
SCHEMA_TECHNIQUES = SCHEMA_CORE
SCHEMA_GAMEPLAY = SCHEMA_CORE
SCHEMA_ECONOMY = SCHEMA_CORE

ALL_SCHEMAS = (SCHEMA_AUTH, SCHEMA_VILLAGES, SCHEMA_CORE, SCHEMA_INVENTORY, SCHEMA_WORKFLOW)
TIMESTAMP_TZ = postgresql.TIMESTAMP(timezone=True)
JSONB = postgresql.JSONB
DECIMAL_VALUE = sa.Numeric(12, 3)


def enum(schema: str, name: str, *values: str) -> postgresql.ENUM:
    """Return a PostgreSQL enum whose type is created by the init migration."""

    return postgresql.ENUM(*values, name=name, schema=schema, create_type=False)


def identity_pk() -> sa.Column:
    """Return the common BIGINT identity primary-key column."""

    return sa.Column(sa.BigInteger(), sa.Identity(), primary_key=True)


def created_at_column() -> sa.Column:
    """Declare a timezone-aware creation timestamp populated by the database."""
    return sa.Column(TIMESTAMP_TZ, nullable=False, server_default=sa.text("now()"))


def updated_at_column() -> sa.Column:
    """Declare a timezone-aware update timestamp with a database default and ORM update expression."""
    return sa.Column(TIMESTAMP_TZ, nullable=False, server_default=sa.text("now()"))


# shinobi enums
character_status_enum = enum(SCHEMA_CORE, "character_status_enum", "pending", "active", "dead", "archived", "rejected")
element_kind_enum = enum(
    SCHEMA_CORE, "element_kind_enum", "simple_chakra", "yin", "yang", "basic_element", "kekkei_genkai"
)
stat_kind_enum = enum(SCHEMA_CORE, "stat_kind_enum", "talent", "skill", "chakra_control")
stat_component_enum = enum(SCHEMA_CORE, "stat_component_enum", "base", "bonus", "temporary")
feature_type_enum = enum(
    SCHEMA_CORE, "feature_type_enum", "unique_talent", "injury", "seal", "curse", "blessing", "title", "other"
)
technique_rank_enum = enum(SCHEMA_CORE, "technique_rank_enum", "E", "D", "C", "B", "A", "S")
combat_technique_type_enum = enum(SCHEMA_CORE, "combat_technique_type_enum", "attack", "defense", "support", "special")
COMBAT_TECHNIQUE_CLASSIFICATION_CHECK = (
    "technique_subtype IS NULL OR (technique_type IS NOT NULL AND (technique_subtype = 'craft' OR "
    "(technique_type = 'support' AND technique_subtype IN "
    "('cloning', 'mode', 'concealment', 'maneuver', 'summon', 'genjutsu', 'terrain')) OR "
    "(technique_type = 'special' AND technique_subtype IN "
    "('puppetry', 'sensory', 'medical', 'sealing')) OR "
    "(technique_type = 'attack' AND technique_subtype IN "
    "('attack_strike', 'attack_spear', 'attack_tempering', 'attack_projectile', "
    "'attack_multiple_projectiles', 'attack_stream', 'attack_gust', 'attack_field', "
    "'attack_throwing', 'attack_hound', 'attack_lasso')) OR "
    "(technique_type = 'defense' AND technique_subtype IN "
    "('defense_tempering', 'defense_wall', 'defense_dome', 'defense_half_dome'))))"
)
social_technique_category_enum = enum(
    SCHEMA_CORE, "social_technique_category_enum", "attack", "defense", "tactical", "flexible"
)
technique_learning_status_enum = enum(SCHEMA_CORE, "technique_learning_status_enum", "learning", "known", "sealed")
post_type_enum = enum(SCHEMA_CORE, "post_type_enum", "solo", "co_role")
post_status_enum = enum(SCHEMA_CORE, "post_status_enum", "pending", "approved", "rejected")
mission_rank_enum = enum(SCHEMA_CORE, "mission_rank_enum", "D", "C", "B", "A", "S")
mission_kind_enum = enum(SCHEMA_CORE, "mission_kind_enum", "ordinary", "event")
mission_status_enum = enum(
    SCHEMA_CORE, "mission_status_enum", "planned", "in_progress", "completed", "failed", "cancelled"
)
mission_result_enum = enum(SCHEMA_CORE, "mission_result_enum", "success", "failure", "mixed", "unknown")
battle_status_enum = enum(SCHEMA_CORE, "battle_status_enum", "planned", "completed", "cancelled")
battle_result_enum = enum(SCHEMA_CORE, "battle_result_enum", "win", "loss", "draw", "unknown")
team_status_enum = enum(SCHEMA_CORE, "team_status_enum", "active", "disbanded")

# inventory enums
item_category_enum = enum(
    SCHEMA_INVENTORY,
    "item_category_enum",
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
)
inventory_location_enum = enum(SCHEMA_INVENTORY, "inventory_location_enum", "carried", "equipped", "storage")
inventory_condition_enum = enum(
    SCHEMA_INVENTORY, "inventory_condition_enum", "new", "good", "worn", "damaged", "broken"
)
inventory_modification_type_enum = enum(
    SCHEMA_INVENTORY,
    "inventory_modification_type_enum",
    "technique",
    "poison",
    "seal",
    "enchantment",
    "craft",
    "damage",
    "custom",
    "other",
)

# village enums
village_status_enum = enum(SCHEMA_VILLAGES, "village_status_enum", "active", "inactive", "archived")
building_status_enum = enum(
    SCHEMA_VILLAGES,
    "building_status_enum",
    "planned",
    "under_construction",
    "active",
    "damaged",
    "closed",
    "archived",
)
village_budget_category_enum = enum(
    SCHEMA_VILLAGES,
    "village_budget_category_enum",
    "opening_balance",
    "mission_income",
    "mission_expense",
    "building",
    "purchase",
    "sale",
    "donation",
    "admin_adjustment",
    "other",
)

# workflow enums
request_type_enum = enum(
    SCHEMA_WORKFLOW,
    "request_type_enum",
    "character_profile",
    "character_registration",
    "post",
    "combat_technique",
    "social_technique",
    "inventory",
    "mission",
    "battle",
    "team",
    "building",
    "village_budget",
    "village_awareness",
    "manual_adjustment",
)
request_status_enum = enum(SCHEMA_WORKFLOW, "request_status_enum", "pending", "approved", "rejected", "cancelled")
profile_request_operation_enum = enum(
    SCHEMA_WORKFLOW, "profile_request_operation_enum", "create", "update", "status_change"
)
technique_request_operation_enum = enum(
    SCHEMA_WORKFLOW,
    "technique_request_operation_enum",
    "learn",
    "create",
    "update_catalog",
    "remove",
    "progress",
)
inventory_request_operation_enum = enum(
    SCHEMA_WORKFLOW,
    "inventory_request_operation_enum",
    "purchase",
    "sale",
    "craft",
    "repair",
    "modify",
    "transfer",
    "grant",
    "remove",
    "quantity_change",
)
mission_request_operation_enum = enum(
    SCHEMA_WORKFLOW, "mission_request_operation_enum", "create", "complete", "cancel", "join"
)
team_request_operation_enum = enum(
    SCHEMA_WORKFLOW,
    "team_request_operation_enum",
    "create",
    "update",
    "add_member",
    "remove_member",
    "change_role",
    "disband",
)
building_request_operation_enum = enum(
    SCHEMA_WORKFLOW,
    "building_request_operation_enum",
    "create",
    "update",
    "status_change",
    "visit",
    "archive",
)
effect_action_enum = enum(SCHEMA_WORKFLOW, "effect_action_enum", "add", "remove", "update")
technique_effect_action_enum = enum(
    SCHEMA_WORKFLOW, "technique_effect_action_enum", "grant", "remove", "progress", "update"
)
technique_kind_enum = enum(SCHEMA_WORKFLOW, "technique_kind_enum", "combat", "social")

# Backward-compatible alias while model modules are imported during the rewrite.
stat_change_layer_enum = stat_component_enum
