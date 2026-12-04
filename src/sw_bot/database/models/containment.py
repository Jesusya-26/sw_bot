# pylint: disable=too-few-public-methods
"""Typed physical remains and the history of containment and prepared techniques."""

import sqlalchemy as sa

from sw_bot.database.base import DeclarativeBase
from sw_bot.database.models._shared import SCHEMA_INVENTORY, TIMESTAMP_TZ, created_at_column, identity_pk


class CharacterRemains(DeclarativeBase):
    """Link a physical body to a historical dossier without changing its owner."""

    __tablename__ = "character_remains"
    __table_args__ = (
        sa.CheckConstraint("retired_at IS NULL OR retired_at >= created_at", name="character_remains_time_valid"),
        sa.Index(
            "character_remains_active_source_idx",
            "source_character_id",
            unique=True,
            postgresql_where=sa.text("retired_at IS NULL"),
        ),
        {"schema": SCHEMA_INVENTORY},
    )

    inventory_item_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey("inventory.inventory_items.inventory_item_id", ondelete="RESTRICT"),
        primary_key=True,
    )
    source_character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey("shinobi.characters.character_id", ondelete="RESTRICT"), nullable=False
    )
    description = sa.Column(sa.Text(), nullable=True)
    source_request_id = sa.Column(sa.BigInteger(), sa.ForeignKey("workflow.requests.request_id"), nullable=True)
    created_at = created_at_column()
    retired_at = sa.Column(TIMESTAMP_TZ, nullable=True)


class ContainedCharacter(DeclarativeBase):
    """Place a living character while preserving life status and account ownership."""

    __tablename__ = "contained_characters"
    __table_args__ = (
        sa.CheckConstraint("placement_kind IN ('stored', 'sealed')", name="contained_characters_kind_valid"),
        sa.CheckConstraint("compartment_index > 0", name="contained_characters_compartment_positive"),
        sa.CheckConstraint("NOT is_stasis OR placement_kind = 'sealed'", name="contained_characters_stasis_sealed"),
        sa.CheckConstraint("released_at IS NULL OR released_at >= created_at", name="contained_characters_time_valid"),
        sa.Index(
            "contained_characters_active_character_idx",
            "character_id",
            unique=True,
            postgresql_where=sa.text("released_at IS NULL"),
        ),
        sa.Index("contained_characters_container_idx", "container_item_id"),
        {"schema": SCHEMA_INVENTORY},
    )

    contained_character_id = identity_pk()
    character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey("shinobi.characters.character_id", ondelete="RESTRICT"), nullable=False
    )
    container_item_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey("inventory.inventory_items.inventory_item_id", ondelete="RESTRICT"),
        nullable=False,
    )
    placement_kind = sa.Column(sa.String(16), nullable=False, server_default=sa.text("'stored'"))
    compartment_index = sa.Column(sa.Integer(), nullable=True)
    actor_character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey("shinobi.characters.character_id", ondelete="RESTRICT"), nullable=True
    )
    sealing_technique_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey("shinobi.combat_techniques.combat_technique_id", ondelete="RESTRICT"),
        nullable=True,
    )
    is_stasis = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
    was_bound = sa.Column(sa.Boolean(), nullable=True)
    was_unconscious = sa.Column(sa.Boolean(), nullable=True)
    source_request_id = sa.Column(sa.BigInteger(), sa.ForeignKey("workflow.requests.request_id"), nullable=True)
    created_at = created_at_column()
    released_at = sa.Column(TIMESTAMP_TZ, nullable=True)


class SealedItem(DeclarativeBase):
    """Record the evidence and release of an item held by a sealing carrier."""

    __tablename__ = "sealed_items"
    __table_args__ = (
        sa.CheckConstraint("item_id <> container_item_id", name="sealed_items_not_self"),
        sa.CheckConstraint("released_at IS NULL OR released_at >= created_at", name="sealed_items_time_valid"),
        sa.Index(
            "sealed_items_active_item_idx", "item_id", unique=True, postgresql_where=sa.text("released_at IS NULL")
        ),
        {"schema": SCHEMA_INVENTORY},
    )

    sealed_item_id = identity_pk()
    item_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey("inventory.inventory_items.inventory_item_id", ondelete="RESTRICT"),
        nullable=False,
    )
    container_item_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey("inventory.inventory_items.inventory_item_id", ondelete="RESTRICT"),
        nullable=False,
    )
    actor_character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey("shinobi.characters.character_id", ondelete="RESTRICT"), nullable=True
    )
    sealing_technique_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey("shinobi.combat_techniques.combat_technique_id", ondelete="RESTRICT"),
        nullable=True,
    )
    source_request_id = sa.Column(sa.BigInteger(), sa.ForeignKey("workflow.requests.request_id"), nullable=True)
    created_at = created_at_column()
    released_at = sa.Column(TIMESTAMP_TZ, nullable=True)


class SealedTechnique(DeclarativeBase):
    """Represent one consumable filling in a reusable physical carrier."""

    __tablename__ = "sealed_techniques"
    __table_args__ = (
        sa.CheckConstraint("sealed_by_ninjutsu >= 0", name="sealed_techniques_sealer_ninjutsu_nonnegative"),
        sa.CheckConstraint("technique_owner_ninjutsu >= 0", name="sealed_techniques_owner_ninjutsu_nonnegative"),
        sa.CheckConstraint("consumed_at IS NULL OR consumed_at >= created_at", name="sealed_techniques_time_valid"),
        sa.Index(
            "sealed_techniques_active_carrier_idx",
            "container_item_id",
            unique=True,
            postgresql_where=sa.text("consumed_at IS NULL"),
        ),
        {"schema": SCHEMA_INVENTORY},
    )

    sealed_technique_id = identity_pk()
    # A historical, moderated preparation fact; it does not grant cargo storage.
    is_artisan_prepared = sa.Column(sa.Boolean(), nullable=False, server_default=sa.false())
    container_item_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey("inventory.inventory_items.inventory_item_id", ondelete="RESTRICT"),
        nullable=False,
    )
    technique_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey("shinobi.combat_techniques.combat_technique_id", ondelete="RESTRICT"),
        nullable=False,
    )
    sealed_by_character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey("shinobi.characters.character_id", ondelete="RESTRICT"), nullable=True
    )
    sealed_by_label = sa.Column(sa.Text(), nullable=True)
    sealed_by_ninjutsu = sa.Column(sa.Numeric(10, 3), nullable=True)
    technique_owner_character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey("shinobi.characters.character_id", ondelete="SET NULL"), nullable=True
    )
    technique_owner_ninjutsu = sa.Column(sa.Numeric(10, 3), nullable=True)
    technique_owner_label = sa.Column(sa.Text(), nullable=True)
    source_feature_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey("shinobi.character_features.feature_id", ondelete="RESTRICT"), nullable=True
    )
    sealing_technique_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey("shinobi.combat_techniques.combat_technique_id", ondelete="RESTRICT"),
        nullable=True,
    )
    source_request_id = sa.Column(sa.BigInteger(), sa.ForeignKey("workflow.requests.request_id"), nullable=True)
    created_at = created_at_column()
    consumed_at = sa.Column(TIMESTAMP_TZ, nullable=True)


class InventoryIntegrityState(DeclarativeBase):
    """Serialize structural writes and coalesce deferred graph validation."""

    __tablename__ = "integrity_state"
    __table_args__ = (
        sa.CheckConstraint("singleton_id = 1", name="inventory_integrity_singleton"),
        {"schema": SCHEMA_INVENTORY},
    )

    singleton_id = sa.Column(sa.Integer(), primary_key=True, autoincrement=False)
    dirty = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
