"""Allow explicit elemental requirements independently of chakra-control statistics."""

# Alembic exposes operations dynamically.
# pylint: disable=invalid-name,no-member
import sqlalchemy as sa
from alembic import op

revision = "x7d688ccc207"
down_revision = "w6c577bbb1f6"
branch_labels = None
depends_on = None


def upgrade():
    """Keep existing definitions intact; control-linked restrictions remain dynamic."""
    op.add_column(
        "combat_techniques", sa.Column("required_element_id", sa.BigInteger(), nullable=True), schema="shinobi"
    )
    op.add_column(
        "combat_techniques",
        sa.Column("access_reviewed", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        schema="shinobi",
    )
    op.create_foreign_key(
        "combat_techniques_required_element_fk",
        "combat_techniques",
        "elements",
        ["required_element_id"],
        ["element_id"],
        source_schema="shinobi",
        referent_schema="shinobi",
        ondelete="RESTRICT",
    )


def downgrade():
    """Do not silently discard access restrictions already assigned by administrators."""
    if (
        op.get_bind()
        .execute(
            sa.text("SELECT EXISTS (SELECT 1 FROM shinobi.combat_techniques WHERE required_element_id IS NOT NULL)")
        )
        .scalar_one()
    ):
        raise RuntimeError("Cannot remove populated technique access requirements; restore the verified backup.")
    op.drop_column("combat_techniques", "access_reviewed", schema="shinobi")
    op.drop_constraint(
        "combat_techniques_required_element_fk", "combat_techniques", schema="shinobi", type_="foreignkey"
    )
    op.drop_column("combat_techniques", "required_element_id", schema="shinobi")
