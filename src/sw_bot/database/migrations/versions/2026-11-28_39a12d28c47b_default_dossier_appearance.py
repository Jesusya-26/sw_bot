"""Allow a character to use the standard layout while retaining saved designs."""

import sqlalchemy as sa
from alembic import op

revision = "39a12d28c47b"
down_revision = "5ed91039b2a4"
branch_labels = None
depends_on = None


def upgrade():
    """Add the built-in appearance switch with existing styles kept as the default."""
    op.add_column(
        "dossier_appearances",
        sa.Column("use_default", sa.Boolean(), nullable=False, server_default=sa.false()),
        schema="shinobi",
    )


def downgrade():
    """Remove the built-in appearance switch from saved dossier styles."""
    op.drop_column("dossier_appearances", "use_default", schema="shinobi")
