# pylint: disable=invalid-name,no-member
"""Keep sealed payload out of its carrier's physical weight."""

import sqlalchemy as sa
from alembic import op

from sw_bot.database.migrations import inventory_weight_sql

revision = "c83d72a110f0"
down_revision = "b72f1e9c40a6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the carrier load calculation that excludes sealed cargo from carried weight."""
    for statement in inventory_weight_sql.UPGRADE_SQL:
        op.execute(sa.text(statement))


def downgrade() -> None:
    """Restore the preceding carried weight calculation."""
    for statement in inventory_weight_sql.DOWNGRADE_SQL:
        op.execute(sa.text(statement))
