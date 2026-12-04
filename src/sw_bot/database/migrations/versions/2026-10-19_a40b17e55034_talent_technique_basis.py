# pylint: disable=invalid-name,no-member
"""Preserve an explicit talent basis for consumable technique fillings."""

import sqlalchemy as sa
from alembic import op

from sw_bot.database.migrations import inventory_instances_sql, inventory_technique_basis_sql

revision = "a40b17e55034"
down_revision = "f39a06d44023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add talent provenance while retaining ordinary equipment sealing guards."""
    op.execute(
        sa.text(
            "ALTER TABLE inventory.sealed_techniques ADD COLUMN source_feature_id bigint, "
            "ADD CONSTRAINT sealed_techniques_fk_source_feature_id__character_features "
            "FOREIGN KEY (source_feature_id) REFERENCES shinobi.character_features(feature_id) ON DELETE RESTRICT"
        )
    )
    op.execute(sa.text(inventory_technique_basis_sql.INSTANCE_SQL))
    op.execute(sa.text("SELECT inventory.validate_structure()"))


def downgrade() -> None:
    """Keep accepted talent provenance until it is explicitly exported and removed."""
    op.execute(
        sa.text(
            "DO $$ BEGIN IF EXISTS (SELECT 1 FROM inventory.sealed_techniques "
            "WHERE source_feature_id IS NOT NULL) THEN "
            "RAISE EXCEPTION 'talent technique downgrade would discard provenance; export and remove it explicitly'; "
            "END IF; END $$"
        )
    )
    previous = next(
        statement
        for statement in inventory_instances_sql.UPGRADE_SQL
        if statement.startswith("CREATE FUNCTION inventory.validate_instance_capabilities()")
    )
    op.execute(sa.text(previous.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)))
    op.execute(sa.text("ALTER TABLE inventory.sealed_techniques DROP COLUMN source_feature_id"))
