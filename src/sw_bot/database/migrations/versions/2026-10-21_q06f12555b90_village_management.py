"""Add registered village rosters and append-only native administration history."""

# Alembic revisions use fixed metadata names and its dynamic operation proxy.
# pylint: disable=invalid-name,no-member

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "q06f12555b90"
down_revision = "p95e01444a89"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create registered building staff, organization membership and village audit records."""
    for table_name, key, target in (
        ("building_staff", "village_building_id", "villages.village_buildings.village_building_id"),
        ("organization_members", "village_document_id", "villages.village_documents.village_document_id"),
    ):
        op.create_table(
            table_name,
            sa.Column(key, sa.BigInteger(), sa.ForeignKey(target, ondelete="CASCADE"), primary_key=True),
            sa.Column(
                "character_id",
                sa.BigInteger(),
                sa.ForeignKey("shinobi.characters.character_id", ondelete="CASCADE"),
                primary_key=True,
            ),
            sa.Column("role", sa.String(128), nullable=True),
            sa.Column("joined_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
            schema="villages",
        )
    op.create_table(
        "village_changes",
        sa.Column("village_change_id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("actor_user_id", sa.BigInteger(), sa.ForeignKey("auth.telegram_users.user_id"), nullable=False),
        sa.Column("village_id", sa.BigInteger(), sa.ForeignKey("villages.villages.village_id"), nullable=False),
        sa.Column("section", sa.String(16), nullable=False),
        sa.Column("entry_id", sa.BigInteger(), nullable=False),
        sa.Column("before", postgresql.JSONB(), nullable=True),
        sa.Column("after", postgresql.JSONB(), nullable=False),
        sa.Column("submission_key", sa.String(96), nullable=False),
        sa.Column("request_digest", sa.String(64), nullable=False),
        sa.Column("result", postgresql.JSONB(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("actor_user_id", "submission_key", name="village_changes_actor_submission_key"),
        sa.CheckConstraint(
            "section IN ('profile','buildings','teams','documents','organizations','awareness','treasury')",
            name="village_changes_section_valid",
        ),
        schema="villages",
    )
    op.create_index(
        "village_changes_village_created_idx", "village_changes", ["village_id", "created_at"], schema="villages"
    )
    op.execute(
        """
        CREATE FUNCTION villages.reject_village_change_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'Village administration history is immutable';
        END;
        $$
    """
    )
    op.execute(
        """
        CREATE TRIGGER village_changes_immutable
        BEFORE UPDATE OR DELETE ON villages.village_changes
        FOR EACH ROW EXECUTE FUNCTION villages.reject_village_change_mutation()
    """
    )


def downgrade() -> None:
    """Remove native village administration records and restore the previous roster schema."""
    op.drop_table("village_changes", schema="villages")
    op.execute("DROP FUNCTION villages.reject_village_change_mutation()")
    op.drop_table("organization_members", schema="villages")
    op.drop_table("building_staff", schema="villages")
