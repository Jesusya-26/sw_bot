# pylint: disable=invalid-name,no-member
"""Allow equipped items without a descriptive equipment slot."""

import sqlalchemy as sa
from alembic import op

revision = "d73e40b88067"
down_revision = "c62d39a77056"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Keep optional slot descriptions restricted to equipped root items."""
    op.drop_constraint("inventory_items_equipment_slot_valid", "inventory_items", schema="inventory", type_="check")
    op.create_check_constraint(
        "inventory_items_equipment_slot_valid",
        "inventory_items",
        "equipment_slot IS NULL OR (parent_item_id IS NULL AND location IS NOT DISTINCT FROM 'equipped')",
        schema="inventory",
    )


def downgrade() -> None:
    """Refuse rollback when it would require inventing a missing slot description."""
    op.execute(
        sa.text(
            """
            DO $$ BEGIN
                IF EXISTS (
                    SELECT 1 FROM inventory.inventory_items
                    WHERE location = 'equipped' AND equipment_slot IS NULL
                ) THEN
                    RAISE EXCEPTION 'equipment slot downgrade requires explicit slots for equipped items';
                END IF;
            END $$
            """
        )
    )
    op.drop_constraint("inventory_items_equipment_slot_valid", "inventory_items", schema="inventory", type_="check")
    op.create_check_constraint(
        "inventory_items_equipment_slot_valid",
        "inventory_items",
        "(location = 'equipped' AND equipment_slot IS NOT NULL) OR "
        "(location IS DISTINCT FROM 'equipped' AND equipment_slot IS NULL)",
        schema="inventory",
    )
