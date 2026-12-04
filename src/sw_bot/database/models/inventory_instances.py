# pylint: disable=too-few-public-methods
"""Personal sealing grants and finite mounts belonging to concrete equipment."""

import sqlalchemy as sa

from sw_bot.database.base import DeclarativeBase
from sw_bot.database.models._shared import (
    DECIMAL_VALUE,
    TIMESTAMP_TZ,
    created_at_column,
    identity_pk,
    technique_rank_enum,
)


class InstanceSealingProfile(DeclarativeBase):
    """Add one explicit sealing channel without changing the shared item catalog."""

    __tablename__ = "instance_sealing_profiles"
    __table_args__ = (
        sa.CheckConstraint("capacity IS NULL OR capacity > 0", name="instance_sealing_capacity_positive"),
        sa.CheckConstraint("capacity_mode IN ('bounded','unbounded')", name="instance_sealing_capacity_mode_valid"),
        sa.CheckConstraint("compartment_count > 0", name="instance_sealing_compartments_positive"),
        sa.CheckConstraint(
            "carrier_size_class IN ('small','medium','large','huge')", name="instance_sealing_size_valid"
        ),
        sa.CheckConstraint(
            "(carrier_size_class='small' AND equivalent_paper_grade='sheet') OR "
            "(carrier_size_class='medium' AND equivalent_paper_grade='medium') OR "
            "(carrier_size_class IN ('large','huge') AND equivalent_paper_grade='large')",
            name="instance_sealing_grade_matches_size",
        ),
        sa.CheckConstraint(
            "NOT (allows_items OR allows_artifacts OR allows_characters OR allows_remains) "
            "OR sealing_technique_id IS NOT NULL",
            name="instance_sealing_equipment_requires_operation",
        ),
        sa.CheckConstraint(
            "NOT supports_stasis OR allows_characters", name="instance_sealing_stasis_requires_characters"
        ),
        sa.CheckConstraint("max_occupants IS NULL OR max_occupants > 0", name="instance_sealing_occupants_positive"),
        sa.CheckConstraint(
            "max_technique_rank IS NULL OR allows_techniques", name="instance_sealing_rank_requires_techniques"
        ),
        sa.CheckConstraint(
            "technique_specialization IS NULL OR (allows_techniques AND "
            "technique_specialization IN ('attack','defense','medical','sensory'))",
            name="instance_sealing_specialization_valid",
        ),
        {"schema": "inventory"},
    )

    inventory_item_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey("inventory.inventory_items.inventory_item_id", ondelete="RESTRICT"),
        primary_key=True,
    )
    source_feature_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey("shinobi.character_features.feature_id", ondelete="RESTRICT"), nullable=False
    )
    allowed_character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey("shinobi.characters.character_id", ondelete="RESTRICT"), nullable=False
    )
    source_request_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey("workflow.requests.request_id", ondelete="RESTRICT"), nullable=True
    )
    sealing_technique_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey("shinobi.combat_techniques.combat_technique_id", ondelete="RESTRICT"),
        nullable=True,
    )
    capacity = sa.Column(DECIMAL_VALUE, nullable=True)
    capacity_mode = sa.Column(sa.String(16), nullable=False, server_default=sa.text("'bounded'"))
    compartment_count = sa.Column(sa.Integer(), nullable=False, server_default=sa.text("1"))
    carrier_size_class = sa.Column(sa.String(16), nullable=False)
    equivalent_paper_grade = sa.Column(sa.String(16), nullable=False)
    allows_items = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
    allows_artifacts = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
    allows_characters = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
    allows_remains = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
    allows_techniques = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
    supports_stasis = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
    max_technique_rank = sa.Column(technique_rank_enum, nullable=True)
    technique_specialization = sa.Column(sa.String(16), nullable=True)
    max_occupants = sa.Column(sa.Integer(), nullable=True)
    created_at = created_at_column()


class ItemMountHost(DeclarativeBase):
    """Give equipment its own installation budget, independently of puppets."""

    __tablename__ = "item_mount_hosts"
    __table_args__ = (
        sa.CheckConstraint("slot_capacity > 0", name="item_mount_hosts_slots_positive"),
        sa.CheckConstraint("part_kind IN ('body','head','limb')", name="item_mount_hosts_part_kind_valid"),
        {"schema": "inventory"},
    )

    inventory_item_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey("inventory.inventory_items.inventory_item_id", ondelete="RESTRICT"),
        primary_key=True,
    )
    slot_capacity = sa.Column(sa.Integer(), nullable=False)
    part_kind = sa.Column(sa.String(16), nullable=False, server_default=sa.text("'limb'"))
    material_code = sa.Column(sa.String(64), nullable=True)
    source_request_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey("workflow.requests.request_id", ondelete="RESTRICT"), nullable=True
    )
    created_at = created_at_column()


class ItemMountInstallation(DeclarativeBase):
    """Keep installation history while sharing the catalog's component rules."""

    __tablename__ = "item_mount_installations"
    __table_args__ = (
        sa.CheckConstraint("component_item_id <> host_item_id", name="item_mount_installations_not_self"),
        sa.CheckConstraint(
            "removed_at IS NULL OR removed_at >= created_at", name="item_mount_installations_time_valid"
        ),
        sa.Index(
            "item_mount_installations_active_component_idx",
            "component_item_id",
            unique=True,
            postgresql_where=sa.text("removed_at IS NULL"),
        ),
        sa.Index("item_mount_installations_host_idx", "host_item_id"),
        {"schema": "inventory"},
    )

    item_mount_installation_id = identity_pk()
    host_item_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey("inventory.item_mount_hosts.inventory_item_id", ondelete="RESTRICT"),
        nullable=False,
    )
    component_item_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey("inventory.inventory_items.inventory_item_id", ondelete="RESTRICT"),
        nullable=False,
    )
    source_request_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey("workflow.requests.request_id", ondelete="RESTRICT"), nullable=True
    )
    created_at = created_at_column()
    removed_at = sa.Column(TIMESTAMP_TZ, nullable=True)
