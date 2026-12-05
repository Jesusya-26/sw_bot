# pylint: disable=too-few-public-methods
"""Concrete puppet structures, installations, and fixed donor selections."""

import sqlalchemy as sa

from sw_bot.database.base import DeclarativeBase
from sw_bot.database.models._shared import (
    SCHEMA_CORE,
    SCHEMA_INVENTORY,
    SCHEMA_WORKFLOW,
    TIMESTAMP_TZ,
    created_at_column,
    identity_pk,
)


class PuppetAssembly(DeclarativeBase):
    """Identify an individual item as a puppet independently of its controller."""

    __tablename__ = "puppet_assemblies"
    __table_args__ = ({"schema": SCHEMA_INVENTORY},)

    inventory_item_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey("inventory.inventory_items.inventory_item_id", ondelete="RESTRICT"),
        primary_key=True,
    )
    source_request_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_WORKFLOW}.requests.request_id"), nullable=True
    )
    created_at = created_at_column()


class DossierPuppet(DeclarativeBase):
    """A named personal storage group in a character's dossier."""

    __tablename__ = "dossier_puppets"
    __table_args__ = (
        sa.UniqueConstraint("puppet_id", "character_id", name="dossier_puppets_id_character_key"),
        sa.Index("dossier_puppets_character_idx", "character_id"),
        {"schema": SCHEMA_INVENTORY},
    )
    puppet_id = identity_pk()
    character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id", ondelete="CASCADE"), nullable=False
    )
    name = sa.Column(sa.String(256), nullable=False)
    description = sa.Column(sa.Text(), nullable=False)


class DossierPuppetModule(DeclarativeBase):
    """Assign one owned inventory stack to at most one personal puppet."""

    __tablename__ = "dossier_puppet_modules"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["puppet_id", "character_id"],
            [f"{SCHEMA_INVENTORY}.dossier_puppets.puppet_id", f"{SCHEMA_INVENTORY}.dossier_puppets.character_id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["inventory_item_id", "character_id"],
            [
                f"{SCHEMA_INVENTORY}.inventory_items.inventory_item_id",
                f"{SCHEMA_INVENTORY}.inventory_items.character_id",
            ],
            ondelete="CASCADE",
        ),
        sa.Index("dossier_puppet_modules_puppet_idx", "puppet_id"),
        {"schema": SCHEMA_INVENTORY},
    )
    inventory_item_id = sa.Column(sa.BigInteger(), primary_key=True, autoincrement=False)
    puppet_id = sa.Column(sa.BigInteger(), nullable=False)
    character_id = sa.Column(sa.BigInteger(), nullable=False)


class PuppetPart(DeclarativeBase):
    """Name a body, head, or individual limb used as an installation point."""

    __tablename__ = "puppet_parts"
    __table_args__ = (
        sa.UniqueConstraint("puppet_item_id", "code", name="puppet_parts_code_key"),
        sa.UniqueConstraint("puppet_part_id", "puppet_item_id", name="puppet_parts_id_assembly_key"),
        sa.CheckConstraint("part_kind IN ('body', 'head', 'limb')", name="puppet_parts_kind_valid"),
        {"schema": SCHEMA_INVENTORY},
    )

    puppet_part_id = identity_pk()
    puppet_item_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey("inventory.puppet_assemblies.inventory_item_id", ondelete="RESTRICT"),
        nullable=False,
    )
    code = sa.Column(sa.String(64), nullable=False)
    name = sa.Column(sa.String(256), nullable=False)
    part_kind = sa.Column(sa.String(16), nullable=False)
    retired_at = sa.Column(TIMESTAMP_TZ, nullable=True)


class PuppetInstallation(DeclarativeBase):
    """Preserve each installation period without duplicating the concrete item."""

    __tablename__ = "puppet_installations"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["puppet_part_id", "puppet_item_id"],
            ["inventory.puppet_parts.puppet_part_id", "inventory.puppet_parts.puppet_item_id"],
            name="puppet_installations_part_assembly_fk",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("component_item_id <> puppet_item_id", name="puppet_installations_not_self"),
        sa.CheckConstraint("removed_at IS NULL OR removed_at >= created_at", name="puppet_installations_time_valid"),
        sa.Index(
            "puppet_installations_active_component_idx",
            "component_item_id",
            unique=True,
            postgresql_where=sa.text("removed_at IS NULL"),
        ),
        sa.Index("puppet_installations_assembly_idx", "puppet_item_id"),
        {"schema": SCHEMA_INVENTORY},
    )

    puppet_installation_id = identity_pk()
    puppet_item_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey("inventory.puppet_assemblies.inventory_item_id", ondelete="RESTRICT"),
        nullable=False,
    )
    component_item_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey("inventory.inventory_items.inventory_item_id", ondelete="RESTRICT"),
        nullable=False,
    )
    puppet_part_id = sa.Column(sa.BigInteger(), nullable=False)
    source_request_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_WORKFLOW}.requests.request_id"), nullable=True
    )
    created_at = created_at_column()
    removed_at = sa.Column(TIMESTAMP_TZ, nullable=True)


class PuppetChakraCore(DeclarativeBase):
    """Keep a core's donor and its one-time selection of three techniques."""

    __tablename__ = "puppet_chakra_cores"
    __table_args__ = (
        sa.CheckConstraint(
            "(element_id IS NULL AND technique_1_id IS NULL AND technique_2_id IS NULL AND technique_3_id IS NULL) OR "
            "(element_id IS NOT NULL AND technique_1_id IS NOT NULL "
            "AND technique_2_id IS NOT NULL AND technique_3_id IS NOT NULL)",
            name="puppet_chakra_cores_selection_complete",
        ),
        sa.CheckConstraint(
            "technique_1_id <> technique_2_id AND technique_1_id <> technique_3_id "
            "AND technique_2_id <> technique_3_id",
            name="puppet_chakra_cores_distinct_techniques",
        ),
        {"schema": SCHEMA_INVENTORY},
    )

    inventory_item_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey("inventory.inventory_items.inventory_item_id", ondelete="RESTRICT"),
        primary_key=True,
    )
    source_character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id", ondelete="RESTRICT"), nullable=False
    )
    element_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.elements.element_id", ondelete="RESTRICT"), nullable=True
    )
    technique_1_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(f"{SCHEMA_CORE}.combat_techniques.combat_technique_id", ondelete="RESTRICT"),
        nullable=True,
    )
    technique_2_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(f"{SCHEMA_CORE}.combat_techniques.combat_technique_id", ondelete="RESTRICT"),
        nullable=True,
    )
    technique_3_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(f"{SCHEMA_CORE}.combat_techniques.combat_technique_id", ondelete="RESTRICT"),
        nullable=True,
    )
