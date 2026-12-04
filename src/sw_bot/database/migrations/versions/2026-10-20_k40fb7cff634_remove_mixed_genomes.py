"""Remove unused combined genome definitions after the catalog split."""

# Alembic installs operation methods on its module proxy at runtime.
# pylint: disable=no-member

from alembic import op

revision = "k40fb7cff634"
down_revision = "j39ea6bee523"
branch_labels = None
depends_on = None


def upgrade():
    """Delete obsolete metadata only when no game record would lose its reference."""
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM shinobi.elements e WHERE e.code IN ('yoton', 'futton') AND (
                    EXISTS (SELECT 1 FROM shinobi.character_elements r WHERE r.element_id = e.element_id)
                    OR EXISTS (SELECT 1 FROM workflow.request_element_effects r WHERE r.element_id = e.element_id)
                    OR EXISTS (SELECT 1 FROM inventory.puppet_chakra_cores r WHERE r.element_id = e.element_id)
                    OR EXISTS (SELECT 1 FROM shinobi.stat_types r WHERE r.element_id = e.element_id)
                )
            ) THEN
                RAISE EXCEPTION 'Mixed genome is referenced: choose its concrete variant before cleanup';
            END IF;
        END;
        $$;
        """
    )
    # Only obsolete import bindings are removed; immutable source archives remain intact.
    op.execute("ALTER TABLE workflow.lineage_catalog_origins DISABLE TRIGGER lineage_catalog_origins_guard_mutation")
    op.execute(
        """
        DELETE FROM workflow.lineage_catalog_origins o USING shinobi.elements e
        WHERE o.element_id = e.element_id AND e.code IN ('yoton', 'futton')
        """
    )
    op.execute("ALTER TABLE workflow.lineage_catalog_origins ENABLE TRIGGER lineage_catalog_origins_guard_mutation")
    op.execute("DELETE FROM shinobi.elements WHERE code IN ('yoton', 'futton')")


def downgrade():
    """Keep this data correction: recreating ambiguous definitions would revive the bug."""
