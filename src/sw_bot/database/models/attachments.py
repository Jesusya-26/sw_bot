"""Durable private upload reservations and retained deletion tombstones."""

# Declarative records carry persistence fields rather than methods.
# pylint: disable=too-few-public-methods

import sqlalchemy as sa

from sw_bot.database.base import DeclarativeBase
from sw_bot.database.models._shared import (
    SCHEMA_AUTH,
    SCHEMA_CORE,
    SCHEMA_VILLAGES,
    SCHEMA_WORKFLOW,
    TIMESTAMP_TZ,
    created_at_column,
    identity_pk,
)


class Attachment(DeclarativeBase):
    """Link a stored file to its owning entity with its media metadata and display order."""

    __tablename__ = "attachments"
    __table_args__ = (
        sa.UniqueConstraint("actor_user_id", "submission_key", name="attachments_actor_submission_key"),
        sa.UniqueConstraint("storage_key", name="attachments_storage_key_key"),
        sa.CheckConstraint(
            "(character_id IS NOT NULL AND village_building_id IS NULL AND mission_id IS NULL) OR "
            "(character_id IS NULL AND village_building_id IS NOT NULL AND mission_id IS NULL) OR "
            "(character_id IS NULL AND village_building_id IS NULL AND mission_id IS NOT NULL)",
            name="attachments_one_target",
        ),
        sa.CheckConstraint("state IN ('pending','ready','deleted')", name="attachments_state_valid"),
        sa.CheckConstraint("mission_id IS NULL OR is_image", name="attachments_mission_image"),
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
        sa.CheckConstraint("storage_key ~ '^[a-f0-9]{32}$'", name="attachments_key_valid").ddl_if(dialect="postgresql"),
        sa.CheckConstraint("sha256 ~ '^[a-f0-9]{64}$'", name="attachments_digest_valid").ddl_if(dialect="postgresql"),
        sa.Index("attachments_character_created_idx", "character_id", "attachment_id"),
        sa.Index("attachments_building_created_idx", "village_building_id", "attachment_id"),
        sa.Index("attachments_mission_created_idx", "mission_id", "attachment_id"),
        sa.Index("attachments_cleanup_idx", "state", "cleanup_checked_at"),
        sa.Index(
            "attachments_one_main_character_idx", "character_id", unique=True, postgresql_where=sa.text("is_main")
        ),
        {"schema": SCHEMA_WORKFLOW},
    )

    attachment_id = identity_pk()
    character_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id"), nullable=True)
    village_building_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_VILLAGES}.village_buildings.village_building_id"), nullable=True
    )
    mission_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(f"{SCHEMA_CORE}.missions.mission_id", name="attachments_mission_fk"),
        nullable=True,
    )
    actor_user_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_AUTH}.telegram_users.user_id"), nullable=False)
    submission_key = sa.Column(sa.String(96), nullable=False)
    storage_key = sa.Column(sa.String(32), nullable=False)
    sha256 = sa.Column(sa.String(64), nullable=False)
    file_name = sa.Column(sa.String(255), nullable=False)
    media_type = sa.Column(sa.String(64), nullable=False)
    byte_size = sa.Column(sa.BigInteger(), nullable=False)
    is_image = sa.Column(sa.Boolean(), nullable=False)
    is_main = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
    state = sa.Column(sa.String(8), nullable=False, server_default=sa.text("'pending'"))
    created_at = created_at_column()
    deleted_at = sa.Column(TIMESTAMP_TZ, nullable=True)
    cleanup_checked_at = sa.Column(TIMESTAMP_TZ, nullable=True)
