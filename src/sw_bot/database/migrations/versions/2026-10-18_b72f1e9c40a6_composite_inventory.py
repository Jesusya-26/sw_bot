# pylint: disable=invalid-name,no-member
"""Add typed puppet structures and durable containment history."""

import sqlalchemy as sa
from alembic import op

from sw_bot.database.migrations import inventory_capacity_sql, inventory_structure_sql, inventory_tables_sql

revision = "b72f1e9c40a6"
down_revision = "f04b8a7329c1"
branch_labels = None
depends_on = None

ALTER_SQL = (
    "ALTER TABLE inventory.item_templates ADD COLUMN sealing_size_class varchar(16), "
    "ADD COLUMN is_artifact boolean, ADD COLUMN projectiles_per_unit numeric(12,3), "
    "ADD COLUMN weapon_class numeric(12,3), "
    "ADD CONSTRAINT item_templates_weapon_class_nonnegative CHECK (weapon_class >= 0), "
    "ADD CONSTRAINT item_templates_sealing_size_valid CHECK (sealing_size_class IN ('small','regular','large')), "
    "ADD CONSTRAINT item_templates_projectiles_positive CHECK (projectiles_per_unit > 0)",
    "ALTER TABLE inventory.inventory_items ADD COLUMN placement_kind varchar(16) NOT NULL DEFAULT 'stored', "
    "ADD COLUMN compartment_index integer, ADD COLUMN is_deployed boolean NOT NULL DEFAULT false, "
    "ADD CONSTRAINT inventory_items_placement_kind_valid CHECK (placement_kind IN ('stored','mounted','sealed')), "
    "ADD CONSTRAINT inventory_items_root_placement_valid CHECK "
    "(parent_item_id IS NOT NULL OR (placement_kind = 'stored' AND compartment_index IS NULL)), "
    "ADD CONSTRAINT inventory_items_compartment_positive CHECK (compartment_index > 0), "
    "ADD CONSTRAINT inventory_items_deployed_root_only CHECK "
    "(NOT is_deployed OR (parent_item_id IS NULL AND location = 'carried')), "
    "DROP CONSTRAINT inventory_items_parent_same_character_fk, "
    "ADD CONSTRAINT inventory_items_parent_same_character_fk FOREIGN KEY (parent_item_id,character_id) "
    "REFERENCES inventory.inventory_items (inventory_item_id,character_id) ON DELETE RESTRICT",
)


def upgrade() -> None:
    """Keep old inventory rows valid while adding explicit structural contracts."""
    for statement in (*ALTER_SQL, *inventory_tables_sql.CREATE_SQL):
        op.execute(sa.text(statement))
    op.execute(sa.text("INSERT INTO inventory.integrity_state (singleton_id) VALUES (1)"))
    for statement in (*inventory_capacity_sql.UPGRADE_SQL, *inventory_structure_sql.UPGRADE_SQL):
        op.execute(sa.text(statement))
    op.execute(sa.text("SELECT inventory.validate_structure()"))


def downgrade() -> None:
    """Refuse loss of accepted structures instead of silently erasing them."""
    op.execute(
        sa.text(
            """
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM inventory.container_profiles)
                OR EXISTS (SELECT 1 FROM inventory.puppet_component_profiles)
                OR EXISTS (SELECT 1 FROM inventory.puppet_assemblies)
                OR EXISTS (SELECT 1 FROM inventory.puppet_parts)
                OR EXISTS (SELECT 1 FROM inventory.puppet_installations)
                OR EXISTS (SELECT 1 FROM inventory.puppet_chakra_cores)
                OR EXISTS (SELECT 1 FROM inventory.character_remains)
                OR EXISTS (SELECT 1 FROM inventory.contained_characters)
                OR EXISTS (SELECT 1 FROM inventory.sealed_items)
                OR EXISTS (SELECT 1 FROM inventory.sealed_techniques)
                OR EXISTS (SELECT 1 FROM inventory.inventory_items
                           WHERE placement_kind <> 'stored' OR compartment_index IS NOT NULL OR is_deployed)
                OR EXISTS (SELECT 1 FROM inventory.item_templates
                           WHERE sealing_size_class IS NOT NULL OR is_artifact IS NOT NULL
                                 OR projectiles_per_unit IS NOT NULL OR weapon_class IS NOT NULL)
            THEN RAISE EXCEPTION 'composite inventory downgrade would discard data; export and remove it explicitly';
            END IF;
        END $$
    """
        )
    )
    for statement in (
        *inventory_structure_sql.DOWNGRADE_SQL,
        *inventory_capacity_sql.DOWNGRADE_SQL,
        *inventory_tables_sql.DROP_SQL,
    ):
        op.execute(sa.text(statement))
    op.execute(
        sa.text(
            "ALTER TABLE inventory.inventory_items DROP CONSTRAINT inventory_items_root_placement_valid, "
            "DROP CONSTRAINT inventory_items_placement_kind_valid, "
            "DROP CONSTRAINT inventory_items_compartment_positive, "
            "DROP CONSTRAINT inventory_items_deployed_root_only, "
            "DROP COLUMN placement_kind, DROP COLUMN compartment_index, DROP COLUMN is_deployed, "
            "DROP CONSTRAINT inventory_items_parent_same_character_fk, "
            "ADD CONSTRAINT inventory_items_parent_same_character_fk FOREIGN KEY (parent_item_id,character_id) "
            "REFERENCES inventory.inventory_items (inventory_item_id,character_id) ON DELETE CASCADE"
        )
    )
    op.execute(
        sa.text(
            "ALTER TABLE inventory.item_templates DROP COLUMN sealing_size_class, "
            "DROP COLUMN is_artifact, DROP COLUMN projectiles_per_unit, DROP COLUMN weapon_class"
        )
    )
