# pylint: disable=invalid-name,no-member
"""Add personal sealing grants and equipment mounts without catalog overrides."""

import sqlalchemy as sa
from alembic import op

from sw_bot.database.migrations import (
    inventory_capacity_sql,
    inventory_instances_sql,
    inventory_instances_tables_sql,
    inventory_puppet_weight_sql,
    inventory_structure_sql,
)

revision = "f39a06d44023"
down_revision = "e28f95c33012"
branch_labels = None
depends_on = None

DOWNGRADE_GUARD_SQL = """DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM inventory.instance_sealing_profiles)
       OR EXISTS (SELECT 1 FROM inventory.item_mount_hosts)
       OR EXISTS (SELECT 1 FROM inventory.item_mount_installations)
       OR EXISTS (SELECT 1 FROM inventory.inventory_items WHERE unit_weight IS NOT NULL)
    THEN RAISE EXCEPTION 'instance inventory downgrade would discard data; export and remove it explicitly'; END IF;
END $$"""

ALTER_SQL = """ALTER TABLE inventory.inventory_items ADD COLUMN unit_weight numeric(12,3),
    ADD CONSTRAINT inventory_items_unit_weight_finite_nonnegative CHECK (
        unit_weight IS NULL OR (unit_weight >= 0 AND CAST(unit_weight AS TEXT) NOT IN ('NaN','Infinity','-Infinity'))
    )"""


def upgrade() -> None:
    """Add typed capabilities and validate the final placement graph."""
    for statement in (ALTER_SQL, *inventory_instances_tables_sql.CREATE_SQL, *inventory_instances_sql.UPGRADE_SQL):
        op.execute(sa.text(statement))
    op.execute(sa.text("SELECT inventory.validate_structure()"))


def downgrade() -> None:
    """Refuse to discard accepted capabilities, installations or their history."""
    op.execute(sa.text(DOWNGRADE_GUARD_SQL))
    old_structure = next(
        statement
        for statement in inventory_structure_sql.UPGRADE_SQL
        if statement.startswith("CREATE FUNCTION inventory.validate_structure()")
    )
    # The preceding revision's frozen contracts are restored, never regenerated from ORM.
    for statement in (
        old_structure.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1),
        *inventory_capacity_sql.UPGRADE_SQL,
        *inventory_puppet_weight_sql.UPGRADE_SQL,
        *inventory_instances_sql.REMOVE_SQL,
        *inventory_instances_tables_sql.DROP_SQL,
        "ALTER TABLE inventory.inventory_items DROP COLUMN unit_weight",
    ):
        op.execute(sa.text(statement))
