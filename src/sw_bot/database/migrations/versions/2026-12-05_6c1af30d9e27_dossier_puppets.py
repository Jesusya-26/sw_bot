"""Store named personal puppets and their module assignments."""

import sqlalchemy as sa
from alembic import op

revision = "6c1af30d9e27"
down_revision = "5a6f9c2d1140"
branch_labels = None
depends_on = None


def upgrade():
    """Create the personal storage and enforce same-character assignments."""
    op.create_table(
        "dossier_puppets",
        sa.Column("puppet_id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "character_id",
            sa.BigInteger(),
            sa.ForeignKey("shinobi.characters.character_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(256), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.UniqueConstraint("puppet_id", "character_id", name="dossier_puppets_id_character_key"),
        schema="inventory",
    )
    op.create_index("dossier_puppets_character_idx", "dossier_puppets", ["character_id"], schema="inventory")
    op.create_table(
        "dossier_puppet_modules",
        sa.Column("inventory_item_id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("puppet_id", sa.BigInteger(), nullable=False),
        sa.Column("character_id", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(
            ["puppet_id", "character_id"],
            ["inventory.dossier_puppets.puppet_id", "inventory.dossier_puppets.character_id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["inventory_item_id", "character_id"],
            ["inventory.inventory_items.inventory_item_id", "inventory.inventory_items.character_id"],
            ondelete="CASCADE",
        ),
        schema="inventory",
    )
    op.create_index("dossier_puppet_modules_puppet_idx", "dossier_puppet_modules", ["puppet_id"], schema="inventory")


def downgrade():
    """Remove personal storage and retain all inventory stacks."""
    op.drop_table("dossier_puppet_modules", schema="inventory")
    op.drop_table("dossier_puppets", schema="inventory")
