"""Attach durable private preview images to missions."""

# Alembic exposes its operation proxy dynamically.
# pylint: disable=invalid-name,no-member

import sqlalchemy as sa
from alembic import op

revision = "v5b466aaa0e5"
down_revision = "u4a355999fd4"
branch_labels = None
depends_on = None


def _protect_reservation(*, mission: bool) -> None:
    """Keep every target identity immutable across upload and deletion transitions."""
    mission_check = (
        "IF NEW.mission_id IS DISTINCT FROM OLD.mission_id THEN RAISE EXCEPTION 'Attachment target is immutable'; END IF;"
        if mission
        else ""
    )
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION workflow.protect_attachment_reservation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'Attachment storage keys must retain durable tombstones';
            END IF;
            {mission_check}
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


def upgrade() -> None:
    """Allow missions to reference a private preview image and register its storage lifecycle."""
    op.alter_column("missions", "village_id", existing_type=sa.BigInteger(), nullable=True, schema="shinobi")
    op.alter_column(
        "mission_request_details", "village_id", existing_type=sa.BigInteger(), nullable=True, schema="workflow"
    )
    op.create_check_constraint(
        "missions_global_audience",
        "missions",
        "village_id IS NOT NULL OR publication_audience IS NULL OR publication_audience = 'all'",
        schema="shinobi",
    )
    op.add_column("attachments", sa.Column("mission_id", sa.BigInteger(), nullable=True), schema="workflow")
    op.create_foreign_key(
        "attachments_mission_fk",
        "attachments",
        "missions",
        ["mission_id"],
        ["mission_id"],
        source_schema="workflow",
        referent_schema="shinobi",
    )
    op.drop_constraint("attachments_one_target", "attachments", schema="workflow", type_="check")
    op.create_check_constraint(
        "attachments_one_target",
        "attachments",
        "(character_id IS NOT NULL AND village_building_id IS NULL AND mission_id IS NULL) OR "
        "(character_id IS NULL AND village_building_id IS NOT NULL AND mission_id IS NULL) OR "
        "(character_id IS NULL AND village_building_id IS NULL AND mission_id IS NOT NULL)",
        schema="workflow",
    )
    op.create_check_constraint(
        "attachments_mission_image", "attachments", "mission_id IS NULL OR is_image", schema="workflow"
    )
    op.create_index(
        "attachments_mission_created_idx", "attachments", ["mission_id", "attachment_id"], schema="workflow"
    )
    _protect_reservation(mission=True)


def downgrade() -> None:
    # Preserve storage tombstones instead of silently orphaning private objects.
    """Remove the mission preview image association and restore earlier attachment checks."""
    op.execute(
        """DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM workflow.attachments WHERE mission_id IS NOT NULL) THEN
            RAISE EXCEPTION 'Mission preview metadata must be retained; restore a pre-upgrade backup';
        END IF;
        IF EXISTS (SELECT 1 FROM shinobi.missions WHERE village_id IS NULL) OR
           EXISTS (SELECT 1 FROM workflow.mission_request_details WHERE village_id IS NULL) THEN
            RAISE EXCEPTION 'Global missions must be retained; restore a pre-upgrade backup';
        END IF;
    END $$"""
    )
    _protect_reservation(mission=False)
    op.drop_index("attachments_mission_created_idx", table_name="attachments", schema="workflow")
    op.drop_constraint("attachments_mission_image", "attachments", schema="workflow", type_="check")
    op.drop_constraint("attachments_one_target", "attachments", schema="workflow", type_="check")
    op.create_check_constraint(
        "attachments_one_target",
        "attachments",
        "(character_id IS NOT NULL AND village_building_id IS NULL) OR "
        "(character_id IS NULL AND village_building_id IS NOT NULL)",
        schema="workflow",
    )
    op.drop_constraint("attachments_mission_fk", "attachments", schema="workflow", type_="foreignkey")
    op.drop_column("attachments", "mission_id", schema="workflow")
    op.drop_constraint("missions_global_audience", "missions", schema="shinobi", type_="check")
    op.alter_column("missions", "village_id", existing_type=sa.BigInteger(), nullable=False, schema="shinobi")
    op.alter_column(
        "mission_request_details", "village_id", existing_type=sa.BigInteger(), nullable=False, schema="workflow"
    )
