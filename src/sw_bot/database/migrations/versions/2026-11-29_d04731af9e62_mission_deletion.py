"""Keep mission history when removing a mission from active views."""

import sqlalchemy as sa
from alembic import op

revision = "d04731af9e62"
down_revision = "39a12d28c47b"
branch_labels = None
depends_on = None


def upgrade():
    """Add the mission deletion timestamp."""
    op.add_column("missions", sa.Column("deleted_at", sa.DateTime(timezone=True)), schema="shinobi")


def downgrade():
    """Remove the mission deletion timestamp."""
    op.drop_column("missions", "deleted_at", schema="shinobi")
