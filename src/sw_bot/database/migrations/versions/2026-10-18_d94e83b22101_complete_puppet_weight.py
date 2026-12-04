# pylint: disable=invalid-name,no-member
"""Count a complete puppet once in physical and sealing loads."""

import sqlalchemy as sa
from alembic import op

from sw_bot.database.migrations import inventory_puppet_weight_sql, inventory_weight_sql

revision = "d94e83b22101"
down_revision = "c83d72a110f0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Use the fixed transport weight for assembled puppets."""
    for statement in inventory_puppet_weight_sql.UPGRADE_SQL:
        op.execute(sa.text(statement))


def downgrade() -> None:
    """Restore the load calculation preceding the assembled puppet weight rule."""
    for statement in inventory_weight_sql.UPGRADE_SQL:
        op.execute(sa.text(statement))
