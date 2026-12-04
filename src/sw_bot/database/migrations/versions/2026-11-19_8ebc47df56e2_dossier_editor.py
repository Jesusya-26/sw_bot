"""Store the dossier editor's design variants without rewriting existing settings."""

# pylint: disable=invalid-name,no-member
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "8ebc47df56e2"
down_revision = "c613b7a40210"
branch_labels = None
depends_on = None


def upgrade():
    """Add the editor's independent settings and optimistic revision."""
    op.add_column(
        "dossier_appearances",
        sa.Column("editor_revision", sa.Integer, nullable=False, server_default="0"),
        schema="shinobi",
    )
    op.add_column(
        "dossier_appearances",
        sa.Column("designs", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        schema="shinobi",
    )


def downgrade():
    """Drop the visual editor's settings while retaining the original theme and text."""
    op.drop_column("dossier_appearances", "designs", schema="shinobi")
    op.drop_column("dossier_appearances", "editor_revision", schema="shinobi")
