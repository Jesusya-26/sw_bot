# pylint: disable=invalid-name,no-member
"""Require an actual sealing operation for every personal technique filling."""

import sqlalchemy as sa
from alembic import op

from sw_bot.database.migrations import inventory_sealing_operation_sql, inventory_technique_basis_sql

revision = "b51c28f66045"
down_revision = "a40b17e55034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Enforce operation rank without changing talent provenance or catalog scrolls."""
    op.execute(sa.text(inventory_sealing_operation_sql.INSTANCE_SQL))
    op.execute(sa.text("SELECT inventory.validate_structure()"))


def downgrade() -> None:
    """Restore the previous validator while preserving every stored record."""
    op.execute(sa.text(inventory_technique_basis_sql.INSTANCE_SQL))
    op.execute(sa.text("SELECT inventory.validate_structure()"))
