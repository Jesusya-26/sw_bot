# pylint: disable=invalid-name,no-member
"""Preserve social-technique states and immutable dossier evidence."""

import sqlalchemy as sa
from alembic import op

revision = "f04b8a7329c1"
down_revision = "e17a4c92b801"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add the optional state and prevent rewriting preserved source evidence."""
    op.execute(
        sa.text(
            "ALTER TABLE shinobi.character_social_techniques "
            "ADD COLUMN status shinobi.technique_learning_status_enum"
        )
    )
    op.execute(
        sa.text(
            """
        CREATE FUNCTION workflow.guard_dossier_source_mutation()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'dossier sources are immutable; upload a new source';
        END $$
    """
        )
    )
    op.execute(
        sa.text(
            """
        CREATE TRIGGER dossier_sources_guard_mutation
        BEFORE UPDATE OR DELETE ON workflow.dossier_sources
        FOR EACH ROW EXECUTE FUNCTION workflow.guard_dossier_source_mutation()
    """
        )
    )


def downgrade() -> None:
    """Restore the previous source contract and remove the optional state."""
    op.execute(sa.text("DROP TRIGGER dossier_sources_guard_mutation ON workflow.dossier_sources"))
    op.execute(sa.text("DROP FUNCTION workflow.guard_dossier_source_mutation()"))
    op.execute(sa.text("ALTER TABLE shinobi.character_social_techniques DROP COLUMN status"))
