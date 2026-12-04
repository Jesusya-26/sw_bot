# pylint: disable=invalid-name,no-member
"""Add catalog change evidence and source-backed inherited abilities."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "e84f51c99078"
down_revision = "d73e40b88067"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Keep imported source text and mutable catalog definitions independently."""
    for table in ("clans", "elements"):
        op.add_column(
            table,
            sa.Column("abilities", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
            schema="shinobi",
        )
        op.add_column(table, sa.Column("source_url", sa.String(1024), nullable=True), schema="shinobi")
        op.add_column(table, sa.Column("source_sha256", sa.String(64), nullable=True), schema="shinobi")
    op.add_column(
        "clans",
        sa.Column("affiliation_kind", sa.String(16), nullable=False, server_default=sa.text("'clan'")),
        schema="shinobi",
    )
    op.add_column(
        "clans",
        sa.Column("related_elements", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        schema="shinobi",
    )
    op.create_check_constraint(
        "clans_affiliation_kind_valid",
        "clans",
        "affiliation_kind IN ('clan','family','cult','community','none')",
        schema="shinobi",
    )
    op.create_table(
        "catalog_changes",
        sa.Column("catalog_change_id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("actor_user_id", sa.BigInteger(), sa.ForeignKey("auth.telegram_users.user_id"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("entry_id", sa.BigInteger(), nullable=False),
        sa.Column("before", postgresql.JSONB(), nullable=True),
        sa.Column("after", postgresql.JSONB(), nullable=False),
        sa.Column("source_batch_id", sa.BigInteger(), nullable=True),
        sa.Column("created_at", postgresql.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("kind IN ('combat','social','item','clan','element')", name="catalog_changes_kind_valid"),
        schema="workflow",
    )
    op.create_index(
        "catalog_changes_target_idx", "catalog_changes", ["kind", "entry_id", "catalog_change_id"], schema="workflow"
    )
    op.execute(
        sa.text(
            """CREATE TRIGGER catalog_changes_guard_mutation BEFORE UPDATE OR DELETE ON workflow.catalog_changes
        FOR EACH ROW EXECUTE FUNCTION workflow.guard_catalog_evidence_mutation()"""
        )
    )
    op.create_table(
        "lineage_catalog_origins",
        sa.Column("lineage_catalog_origin_id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "source_document_id",
            sa.BigInteger(),
            sa.ForeignKey("workflow.catalog_source_documents.source_document_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column(
            "clan_id", sa.BigInteger(), sa.ForeignKey("shinobi.clans.clan_id", ondelete="RESTRICT"), nullable=True
        ),
        sa.Column(
            "element_id",
            sa.BigInteger(),
            sa.ForeignKey("shinobi.elements.element_id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("candidate_sha256", sa.String(64), nullable=False),
        sa.Column("target_snapshot", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", postgresql.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("source_document_id", "code", name="lineage_catalog_origins_source_code_key"),
        sa.CheckConstraint(
            "(clan_id IS NOT NULL AND element_id IS NULL) OR (clan_id IS NULL AND element_id IS NOT NULL)",
            name="lineage_catalog_origins_one_target",
        ),
        schema="workflow",
    )
    op.execute(
        sa.text(
            """CREATE TRIGGER lineage_catalog_origins_guard_mutation BEFORE UPDATE OR DELETE ON workflow.lineage_catalog_origins
        FOR EACH ROW EXECUTE FUNCTION workflow.guard_catalog_evidence_mutation()"""
        )
    )


def downgrade() -> None:
    """Remove administration metadata without modifying character-owned records."""
    op.drop_table("lineage_catalog_origins", schema="workflow")
    op.drop_table("catalog_changes", schema="workflow")
    op.drop_constraint("clans_affiliation_kind_valid", "clans", schema="shinobi", type_="check")
    for column in ("related_elements", "affiliation_kind"):
        op.drop_column("clans", column, schema="shinobi")
    for table in ("clans", "elements"):
        for column in ("abilities", "source_url", "source_sha256"):
            op.drop_column(table, column, schema="shinobi")
