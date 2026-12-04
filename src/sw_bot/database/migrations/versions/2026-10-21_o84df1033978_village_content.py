"""Add village content, capabilities, and explicit import identity."""

# pylint: disable=invalid-name,no-member

import sqlalchemy as sa
from alembic import op

revision = "o84df1033978"
down_revision = "n73ce0f22867"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add typed village capabilities, documents and identifiers for data import."""
    for column in (
        sa.Column("leader_name", sa.String(256), nullable=True),
        sa.Column("budget_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("buildings_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("budget_confirmed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("base_farms", sa.Integer(), nullable=True),
        sa.Column("base_mines", sa.Integer(), nullable=True),
        sa.Column("source_storage_key", sa.String(1024), nullable=True),
        sa.Column("source_sha256", sa.String(64), nullable=True),
        sa.Column("import_digest", sa.String(64), nullable=True),
        sa.Column("imported_at", sa.TIMESTAMP(timezone=True), nullable=True),
    ):
        op.add_column("villages", column, schema="villages")
    for name in ("farms", "mines"):
        op.create_check_constraint(
            f"villages_base_{name}_nonnegative",
            "villages",
            f"base_{name} IS NULL OR base_{name} >= 0",
            schema="villages",
        )
    op.execute(
        "UPDATE villages.villages SET budget_enabled=false, buildings_enabled=false WHERE code IN ('suna','shiga')"
    )
    for column in (
        sa.Column("parent_building_id", sa.BigInteger(), nullable=True),
        sa.Column("is_complex", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("import_key", sa.String(256), nullable=True),
        sa.Column("source_url", sa.String(1024), nullable=True),
    ):
        op.add_column("village_buildings", column, schema="villages")
    op.create_unique_constraint(
        "village_buildings_village_import_key", "village_buildings", ["village_id", "import_key"], schema="villages"
    )
    op.create_unique_constraint(
        "village_buildings_village_id_key",
        "village_buildings",
        ["village_id", "village_building_id"],
        schema="villages",
    )
    op.create_foreign_key(
        "village_buildings_parent_same_village_fk",
        "village_buildings",
        "village_buildings",
        ["village_id", "parent_building_id"],
        ["village_id", "village_building_id"],
        source_schema="villages",
        referent_schema="villages",
    )
    op.create_check_constraint(
        "village_buildings_parent_not_self",
        "village_buildings",
        "parent_building_id IS NULL OR parent_building_id <> village_building_id",
        schema="villages",
    )
    for column in (
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("import_key", sa.String(256), nullable=True),
        sa.Column("source_url", sa.String(1024), nullable=True),
    ):
        op.add_column("teams", column, schema="shinobi")
    op.create_unique_constraint("teams_village_import_key", "teams", ["village_id", "import_key"], schema="shinobi")
    op.create_table(
        "village_documents",
        sa.Column("village_document_id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "village_id",
            sa.BigInteger(),
            sa.ForeignKey("villages.villages.village_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("import_key", sa.String(256), nullable=False),
        sa.Column("title", sa.String(256), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("source_url", sa.String(1024), nullable=True),
        sa.Column("is_private", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.UniqueConstraint("village_id", "import_key", name="village_documents_village_import_key"),
        sa.CheckConstraint("kind IN ('document','organization','note')", name="village_documents_kind_valid"),
        schema="villages",
    )
    op.execute(
        "INSERT INTO villages.building_types(code,name) VALUES "
        "('industrial','Промышленное сооружение'),('special','Особое сооружение'),('complex','Комплекс') "
        "ON CONFLICT (code) DO NOTHING"
    )


def downgrade() -> None:
    # Text content and source identity cannot be reconstructed by the older schema.
    """Remove village content fields and restore the preceding village schema."""
    op.execute(
        "DO $$ BEGIN RAISE EXCEPTION 'village content downgrade would discard "
        "imported descriptions and source identity'; END $$"
    )
