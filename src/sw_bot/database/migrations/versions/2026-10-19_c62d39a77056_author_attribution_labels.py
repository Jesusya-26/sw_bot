# pylint: disable=invalid-name,no-member
"""Preserve reviewed author signatures independently of character links."""

import sqlalchemy as sa
from alembic import op

revision = "c62d39a77056"
down_revision = "b51c28f66045"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Allow accepted external signatures without creating character records."""
    op.add_column("item_modifications", sa.Column("author_label", sa.Text(), nullable=True), schema="inventory")
    op.add_column("sealed_techniques", sa.Column("sealed_by_label", sa.Text(), nullable=True), schema="inventory")


def downgrade() -> None:
    """Remove signature fields while retaining all character links."""
    op.drop_column("sealed_techniques", "sealed_by_label", schema="inventory")
    op.drop_column("item_modifications", "author_label", schema="inventory")
