"""Create reusable feature definitions for existing and future character features."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "a14e9c2b7f60"
down_revision = "d53f7fc32c18"
branch_labels = None
depends_on = None

SCHEMA = "shinobi"
KINDS = "'combat','social','item','clan','element'"


def _catalog_kinds(kinds):
    """Replace the catalog audit constraint with the kinds supported by this revision."""
    op.drop_constraint("catalog_changes_kind_valid", "catalog_changes", schema="workflow", type_="check")
    op.create_check_constraint("catalog_changes_kind_valid", "catalog_changes", f"kind IN ({kinds})", schema="workflow")


def upgrade():
    """Seed one definition per identical active feature and retain individual history."""
    op.create_table(
        "feature_definitions",
        sa.Column("definition_id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "feature_type", postgresql.ENUM(name="feature_type_enum", schema=SCHEMA, create_type=False), nullable=False
        ),
        sa.Column("name", sa.String(256), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("retired_at", sa.DateTime(timezone=True)),
        schema=SCHEMA,
    )
    op.add_column("character_features", sa.Column("definition_id", sa.BigInteger()), schema=SCHEMA)
    op.create_foreign_key(
        "character_features_definition_id_fkey",
        "character_features",
        "feature_definitions",
        ["definition_id"],
        ["definition_id"],
        source_schema=SCHEMA,
        referent_schema=SCHEMA,
        ondelete="SET NULL",
    )
    op.create_index(
        "character_features_definition_active_idx", "character_features", ["definition_id", "is_active"], schema=SCHEMA
    )
    op.execute(
        """
        INSERT INTO shinobi.feature_definitions (feature_type, name, description)
        SELECT DISTINCT feature_type, name, description FROM shinobi.character_features WHERE is_active
    """
    )
    op.execute(
        """
        UPDATE shinobi.character_features AS f SET definition_id = d.definition_id
        FROM shinobi.feature_definitions AS d
        WHERE f.is_active AND (f.feature_type, f.name, f.description) = (d.feature_type, d.name, d.description)
    """
    )
    _catalog_kinds(KINDS + ",'feature'")


def downgrade():
    """Keep the character feature snapshots when removing catalog support."""
    op.execute("DELETE FROM workflow.catalog_changes WHERE kind = 'feature'")
    _catalog_kinds(KINDS)
    op.drop_index("character_features_definition_active_idx", table_name="character_features", schema=SCHEMA)
    op.drop_constraint("character_features_definition_id_fkey", "character_features", schema=SCHEMA, type_="foreignkey")
    op.drop_column("character_features", "definition_id", schema=SCHEMA)
    op.drop_table("feature_definitions", schema=SCHEMA)
