"""Add private attachment reservations, gallery selection, and durable deletion tombstones."""

# Alembic revisions use fixed metadata names and its dynamic operation proxy.
# pylint: disable=invalid-name,no-member

import sqlalchemy as sa
from alembic import op

revision = "r17023666ca1"
down_revision = "q06f12555b90"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create private attachment metadata, gallery associations and durable file deletion records."""
    op.create_table(
        "attachments",
        sa.Column("attachment_id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("character_id", sa.BigInteger(), sa.ForeignKey("shinobi.characters.character_id"), nullable=True),
        sa.Column(
            "village_building_id",
            sa.BigInteger(),
            sa.ForeignKey("villages.village_buildings.village_building_id"),
            nullable=True,
        ),
        sa.Column("actor_user_id", sa.BigInteger(), sa.ForeignKey("auth.telegram_users.user_id"), nullable=False),
        sa.Column("submission_key", sa.String(96), nullable=False),
        sa.Column("storage_key", sa.String(32), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("file_name", sa.String(255), nullable=False),
        sa.Column("media_type", sa.String(64), nullable=False),
        sa.Column("byte_size", sa.BigInteger(), nullable=False),
        sa.Column("is_image", sa.Boolean(), nullable=False),
        sa.Column("is_main", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("state", sa.String(8), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("cleanup_checked_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.UniqueConstraint("actor_user_id", "submission_key", name="attachments_actor_submission_key"),
        sa.UniqueConstraint("storage_key", name="attachments_storage_key_key"),
        sa.CheckConstraint(
            "(character_id IS NOT NULL AND village_building_id IS NULL) OR "
            "(character_id IS NULL AND village_building_id IS NOT NULL)",
            name="attachments_one_target",
        ),
        sa.CheckConstraint("state IN ('pending','ready','deleted')", name="attachments_state_valid"),
        sa.CheckConstraint("byte_size BETWEEN 1 AND 10485760", name="attachments_size_valid"),
        sa.CheckConstraint(
            "(is_image AND media_type IN ('image/jpeg','image/png','image/gif','image/webp')) OR "
            "(NOT is_image AND media_type = 'application/octet-stream')",
            name="attachments_media_valid",
        ),
        sa.CheckConstraint(
            "NOT is_main OR (is_image AND character_id IS NOT NULL AND state = 'ready')",
            name="attachments_main_ready_character_image",
        ),
        sa.CheckConstraint("(state = 'deleted') = (deleted_at IS NOT NULL)", name="attachments_deleted_timestamp"),
        sa.CheckConstraint("storage_key ~ '^[a-f0-9]{32}$'", name="attachments_key_valid"),
        sa.CheckConstraint("sha256 ~ '^[a-f0-9]{64}$'", name="attachments_digest_valid"),
        schema="workflow",
    )
    op.create_index(
        "attachments_character_created_idx", "attachments", ["character_id", "attachment_id"], schema="workflow"
    )
    op.create_index(
        "attachments_building_created_idx", "attachments", ["village_building_id", "attachment_id"], schema="workflow"
    )
    op.create_index("attachments_cleanup_idx", "attachments", ["state", "cleanup_checked_at"], schema="workflow")
    op.create_index(
        "attachments_one_main_character_idx",
        "attachments",
        ["character_id"],
        unique=True,
        schema="workflow",
        postgresql_where=sa.text("is_main"),
    )
    op.execute(
        """
        CREATE FUNCTION workflow.protect_attachment_reservation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'Attachment storage keys must retain durable tombstones';
            END IF;
            IF ROW(NEW.attachment_id, NEW.character_id, NEW.village_building_id, NEW.actor_user_id,
                   NEW.submission_key, NEW.storage_key, NEW.sha256, NEW.file_name,
                   NEW.media_type, NEW.byte_size, NEW.is_image, NEW.created_at)
               IS DISTINCT FROM
               ROW(OLD.attachment_id, OLD.character_id, OLD.village_building_id, OLD.actor_user_id,
                   OLD.submission_key, OLD.storage_key, OLD.sha256, OLD.file_name,
                   OLD.media_type, OLD.byte_size, OLD.is_image, OLD.created_at) THEN
                RAISE EXCEPTION 'Attachment reservation metadata is immutable';
            END IF;
            IF (OLD.state = 'deleted' AND NEW.state <> 'deleted') OR
               (OLD.state = 'ready' AND NEW.state = 'pending') THEN
                RAISE EXCEPTION 'Attachment state transition is not reversible';
            END IF;
            RETURN NEW;
        END;
        $$
    """
    )
    op.execute(
        """
        CREATE TRIGGER attachments_protect_reservation
        BEFORE UPDATE OR DELETE ON workflow.attachments
        FOR EACH ROW EXECUTE FUNCTION workflow.protect_attachment_reservation()
    """
    )


def downgrade() -> None:
    """Remove the attachment schema and its supporting constraints."""
    op.drop_table("attachments", schema="workflow")
    op.execute("DROP FUNCTION workflow.protect_attachment_reservation()")
