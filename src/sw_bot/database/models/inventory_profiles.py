# pylint: disable=too-few-public-methods
"""Typed catalog capabilities for storage and installed puppet components."""

import sqlalchemy as sa

from sw_bot.database.base import DeclarativeBase
from sw_bot.database.models._shared import DECIMAL_VALUE, SCHEMA_INVENTORY, technique_rank_enum

__all__ = ["ContainerProfile", "PuppetComponentProfile"]


class ContainerProfile(DeclarativeBase):
    """Storage capabilities supplementing a template's own weight and capacity."""

    __tablename__ = "container_profiles"
    __table_args__ = (
        sa.CheckConstraint("storage_kind IN ('physical', 'sealing')", name="container_profiles_storage_kind_valid"),
        sa.CheckConstraint("capacity_unit IN ('weight', 'projectile')", name="container_profiles_capacity_unit_valid"),
        sa.CheckConstraint("capacity_mode IN ('bounded', 'unbounded')", name="container_profiles_capacity_mode_valid"),
        sa.CheckConstraint("compartment_count > 0", name="container_profiles_compartments_positive"),
        sa.CheckConstraint(
            "paper_grade IS NULL OR paper_grade IN ('sheet', 'medium', 'large')",
            name="container_profiles_paper_grade_valid",
        ),
        sa.CheckConstraint(
            "(storage_kind = 'sealing' AND paper_grade IS NOT NULL) OR "
            "(storage_kind = 'physical' AND paper_grade IS NULL)",
            name="container_profiles_paper_matches_storage",
        ),
        sa.CheckConstraint(
            "NOT is_prepared OR storage_kind = 'sealing'", name="container_profiles_prepared_is_sealing"
        ),
        sa.CheckConstraint(
            "max_technique_rank IS NULL OR max_technique_rank IN ('E', 'D', 'C', 'B', 'A', 'S')",
            name="container_profiles_technique_rank_valid",
        ),
        sa.CheckConstraint(
            "max_technique_rank IS NULL OR allows_techniques",
            name="container_profiles_rank_requires_techniques",
        ),
        sa.CheckConstraint(
            "technique_specialization IS NULL OR "
            "technique_specialization IN ('attack', 'defense', 'medical', 'sensory')",
            name="container_profiles_specialization_valid",
        ),
        sa.CheckConstraint(
            "technique_specialization IS NULL OR allows_techniques",
            name="container_profiles_specialization_requires_techniques",
        ),
        sa.CheckConstraint(
            "NOT supports_stasis OR allows_characters", name="container_profiles_stasis_requires_characters"
        ),
        sa.CheckConstraint("max_occupants IS NULL OR max_occupants > 0", name="container_profiles_occupants_positive"),
        {"schema": SCHEMA_INVENTORY},
    )

    item_template_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(f"{SCHEMA_INVENTORY}.item_templates.item_template_id", ondelete="RESTRICT"),
        primary_key=True,
    )
    storage_kind = sa.Column(sa.String(16), nullable=False)
    capacity_unit = sa.Column(sa.String(24), nullable=False, server_default=sa.text("'weight'"))
    capacity_mode = sa.Column(sa.String(16), nullable=False, server_default=sa.text("'bounded'"))
    projectiles_are_unbounded = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
    compartment_count = sa.Column(sa.Integer(), nullable=False, server_default=sa.text("1"))
    paper_grade = sa.Column(sa.String(16), nullable=True)
    allows_items = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("true"))
    allows_artifacts = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
    allows_characters = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
    allows_remains = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
    allows_techniques = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
    supports_stasis = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
    is_prepared = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
    max_technique_rank = sa.Column(technique_rank_enum, nullable=True)
    technique_specialization = sa.Column(sa.String(16), nullable=True)
    can_cut = sa.Column(sa.Boolean(), nullable=True)
    max_occupants = sa.Column(sa.Integer(), nullable=True)
    rule_code = sa.Column(sa.String(64), nullable=True)


class PuppetComponentProfile(DeclarativeBase):
    """Catalog installation costs, effects, and dependencies of a component."""

    __tablename__ = "puppet_component_profiles"
    __table_args__ = (
        sa.CheckConstraint(
            "component_kind IN "
            "('body', 'mobility', 'mobility_upgrade', 'mechanism', 'chakra_core', 'extra_limb', 'other')",
            name="puppet_component_profiles_kind_valid",
        ),
        sa.CheckConstraint("slot_cost > 0", name="puppet_component_profiles_slot_cost_positive"),
        sa.CheckConstraint("units_per_installation > 0", name="puppet_component_profiles_units_positive"),
        sa.CheckConstraint(
            "mount_scope IN ('any', 'body', 'limb')", name="puppet_component_profiles_mount_scope_valid"
        ),
        sa.CheckConstraint(
            "armor_points IS NULL OR armor_points >= 0", name="puppet_component_profiles_armor_nonnegative"
        ),
        sa.CheckConstraint("agility IS NULL OR agility > 0", name="puppet_component_profiles_agility_positive"),
        sa.CheckConstraint(
            "melee_actions IS NULL OR melee_actions > 0", name="puppet_component_profiles_melee_actions_positive"
        ),
        sa.CheckConstraint(
            "agility_bonus IS NULL OR agility_bonus >= 0", name="puppet_component_profiles_agility_bonus_nonnegative"
        ),
        sa.CheckConstraint(
            "melee_actions_bonus IS NULL OR melee_actions_bonus >= 0",
            name="puppet_component_profiles_melee_bonus_nonnegative",
        ),
        sa.CheckConstraint(
            "max_per_puppet IS NULL OR max_per_puppet > 0", name="puppet_component_profiles_max_per_puppet_positive"
        ),
        sa.CheckConstraint(
            "requires_component_template_id IS NULL OR requires_component_template_id <> item_template_id",
            name="puppet_component_profiles_dependency_not_self",
        ),
        sa.CheckConstraint(
            "projectile_speed IS NULL OR projectile_speed >= 0",
            name="puppet_component_profiles_projectile_speed_nonnegative",
        ),
        {"schema": SCHEMA_INVENTORY},
    )

    item_template_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(f"{SCHEMA_INVENTORY}.item_templates.item_template_id", ondelete="RESTRICT"),
        primary_key=True,
    )
    component_kind = sa.Column(sa.String(24), nullable=False)
    slot_cost = sa.Column(sa.Integer(), nullable=False)
    units_per_installation = sa.Column(DECIMAL_VALUE, nullable=False, server_default=sa.text("1"))
    mount_scope = sa.Column(sa.String(16), nullable=False, server_default=sa.text("'any'"))
    material_code = sa.Column(sa.String(64), nullable=True)
    armor_points = sa.Column(DECIMAL_VALUE, nullable=True)
    agility = sa.Column(sa.Integer(), nullable=True)
    melee_actions = sa.Column(sa.Integer(), nullable=True)
    agility_bonus = sa.Column(sa.Integer(), nullable=True)
    melee_actions_bonus = sa.Column(sa.Integer(), nullable=True)
    max_per_puppet = sa.Column(sa.Integer(), nullable=True)
    requires_component_template_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(f"{SCHEMA_INVENTORY}.puppet_component_profiles.item_template_id", ondelete="RESTRICT"),
        nullable=True,
    )
    requires_matching_body_material = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
    projectile_speed = sa.Column(DECIMAL_VALUE, nullable=True)
    immobilizes_when_deployed = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
