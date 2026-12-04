"""Add private character models with independent player visibility."""

# pylint: disable=invalid-name,no-member
import sqlalchemy as sa
from alembic import op

revision = "7bb25417e92d"
down_revision = "f09a3c7b2d14"
branch_labels = None
depends_on = None


def upgrade():
    """Store the current GLB pointer and its optimistic revision."""
    op.create_table(
        "character_models",
        sa.Column("character_id", sa.BigInteger, primary_key=True),
        sa.Column("storage_key", sa.String(32), nullable=False, unique=True),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("byte_size", sa.Integer, nullable=False),
        sa.Column("file_name", sa.String(255), nullable=False),
        sa.Column("enabled", sa.Boolean, nullable=False),
        sa.Column("revision", sa.Integer, nullable=False),
        sa.ForeignKeyConstraint(["character_id"], ["shinobi.characters.character_id"], ondelete="CASCADE"),
        sa.CheckConstraint("byte_size BETWEEN 1 AND 10485760", name="character_models_size_valid"),
        sa.CheckConstraint("revision > 0", name="character_models_revision_positive"),
        schema="shinobi",
    )


def downgrade():
    """Remove model references from the database."""
    op.drop_table("character_models", schema="shinobi")
