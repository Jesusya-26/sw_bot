"""Schedule publications without replaying the archive."""

from alembic import op

revision = "3ab7c481d901"
down_revision = "c7a94d2e8b61"
branch_labels = None
depends_on = None


def upgrade():
    """Backfill existing publications as already distributed."""
    op.execute(
        """ALTER TABLE auth.shinobipass_content
        ADD COLUMN audience varchar(8) NOT NULL DEFAULT 'pass'
            CONSTRAINT shinobipass_audience CHECK (audience IN ('admins','pass','all')),
        ADD COLUMN entities jsonb NOT NULL DEFAULT '[]',
        ADD COLUMN publish_at timestamptz,
        ADD COLUMN queued_at timestamptz,
        DROP CONSTRAINT shinobipass_content_feature_key"""
    )
    op.execute("UPDATE auth.shinobipass_content SET queued_at=created_at")
    op.execute(
        "CREATE UNIQUE INDEX shinobipass_live_feature ON auth.shinobipass_content(feature_key) WHERE removed_at IS NULL"
    )


def downgrade():
    """Restore the old key constraint, retaining live assignments."""
    op.execute("DROP INDEX auth.shinobipass_live_feature")
    op.execute("UPDATE auth.shinobipass_content SET feature_key=NULL WHERE removed_at IS NOT NULL")
    op.execute(
        """ALTER TABLE auth.shinobipass_content
        ADD CONSTRAINT shinobipass_content_feature_key UNIQUE(feature_key),
        DROP COLUMN audience, DROP COLUMN entities, DROP COLUMN publish_at, DROP COLUMN queued_at"""
    )
