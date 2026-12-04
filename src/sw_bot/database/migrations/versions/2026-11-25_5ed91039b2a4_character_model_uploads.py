"""Store resumable character model uploads until they are complete."""

# pylint: disable=invalid-name,no-member
import sqlalchemy as sa
from alembic import op

revision = "5ed91039b2a4"
down_revision = "925ca4f51b6e"
branch_labels = None
depends_on = None


def upgrade():
    """Create the bounded upload staging tables."""
    op.create_table(
        "character_model_uploads",
        sa.Column("user_id", sa.BigInteger, primary_key=True),
        sa.Column("character_id", sa.BigInteger, nullable=False),
        sa.Column("upload_id", sa.String(36), nullable=False),
        sa.Column("file_name", sa.String(255), nullable=False),
        sa.Column("byte_size", sa.Integer, nullable=False),
        sa.Column("revision", sa.Integer, nullable=False),
        sa.Column("next_part", sa.Integer, nullable=False),
        sa.Column("completed", sa.Boolean, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["auth.telegram_users.user_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["character_id"], ["shinobi.characters.character_id"], ondelete="CASCADE"),
        schema="shinobi",
    )
    op.create_table(
        "character_model_upload_parts",
        sa.Column("user_id", sa.BigInteger, primary_key=True),
        sa.Column("part_index", sa.Integer, primary_key=True),
        sa.Column("content", sa.LargeBinary, nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["shinobi.character_model_uploads.user_id"], ondelete="CASCADE"),
        sa.CheckConstraint("length(content) BETWEEN 1 AND 1048576", name="character_model_upload_parts_size_valid"),
        schema="shinobi",
    )


def downgrade():
    """Remove staged uploads."""
    op.drop_table("character_model_upload_parts", schema="shinobi")
    op.drop_table("character_model_uploads", schema="shinobi")
