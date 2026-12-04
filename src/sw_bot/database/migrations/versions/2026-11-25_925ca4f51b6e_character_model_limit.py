"""Raise the character model limit to 80 MiB."""

# pylint: disable=invalid-name,no-member
from alembic import op

revision = "925ca4f51b6e"
down_revision = "7bb25417e92d"
branch_labels = None
depends_on = None


def _replace_limit(byte_size):
    """Replace just the model size constraint."""
    op.drop_constraint("character_models_size_valid", "character_models", schema="shinobi", type_="check")
    op.create_check_constraint(
        "character_models_size_valid", "character_models", f"byte_size BETWEEN 1 AND {byte_size}", schema="shinobi"
    )


def upgrade():
    """Allow larger GLB files."""
    _replace_limit(83886080)


def downgrade():
    """Restore the original limit when all saved models fit it."""
    _replace_limit(10485760)
