"""Allow administrators to keep multiple separate catalog import previews."""

import sqlalchemy as sa
from alembic import op

revision = "7e306f4b39d1"
down_revision = "a14e9c2b7f60"
branch_labels = None
depends_on = None

INDEX = "workflow_drafts_owner_kind_active_idx"
ACTIVE = "NOT is_closed AND request_id IS NULL"


def _replace_index(predicate):
    """Rebuild the draft uniqueness index with the revision's partial-index predicate."""
    op.drop_index(INDEX, table_name="workflow_drafts", schema="workflow")
    op.create_index(
        INDEX,
        "workflow_drafts",
        ["owner_user_id", "draft_kind"],
        schema="workflow",
        unique=True,
        postgresql_where=sa.text(predicate),
    )


def upgrade():
    """Keep the one-open-draft rule for workflows other than catalog import."""
    _replace_index(ACTIVE + " AND draft_kind <> 'catalog_batch'")


def downgrade():
    """Restore the old rule when each administrator has at most one open import."""
    _replace_index(ACTIVE)
