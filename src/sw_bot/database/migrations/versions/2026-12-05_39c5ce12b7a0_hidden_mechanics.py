"""Store optional non-public lineage and genome mechanics."""

import sqlalchemy as sa
from alembic import op

revision = "39c5ce12b7a0"
down_revision = "9bc67c1a08f2"
branch_labels = None
depends_on = None


def upgrade():
    """Add nullable mechanics fields without changing existing definitions."""
    for table in ("clans", "elements"):
        op.add_column(table, sa.Column("hidden_mechanics", sa.Text()), schema="shinobi")
    op.create_check_constraint(
        "elements_hidden_mechanics_genome_only",
        "elements",
        "hidden_mechanics IS NULL OR kind = 'kekkei_genkai' OR is_dojutsu",
        schema="shinobi",
    )


def downgrade():
    """Remove mechanics fields and their element eligibility rule."""
    op.drop_constraint("elements_hidden_mechanics_genome_only", "elements", schema="shinobi", type_="check")
    for table in ("elements", "clans"):
        op.drop_column(table, "hidden_mechanics", schema="shinobi")
