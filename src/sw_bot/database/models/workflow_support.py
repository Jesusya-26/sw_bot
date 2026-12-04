# pylint: disable=too-few-public-methods
"""Persistent import sources, conversations, approved snapshots and delivery queue."""

import sqlalchemy as sa

from sw_bot.database.base import DeclarativeBase
from sw_bot.database.models._shared import (
    JSONB,
    SCHEMA_AUTH,
    SCHEMA_WORKFLOW,
    TIMESTAMP_TZ,
    created_at_column,
    identity_pk,
    updated_at_column,
)


def _user_fk():
    """Declare the account reference used by workflow metadata."""
    return sa.ForeignKey(f"{SCHEMA_AUTH}.telegram_users.user_id")


def _request_fk():
    """Declare the request reference used by workflow metadata."""
    return sa.ForeignKey(f"{SCHEMA_WORKFLOW}.requests.request_id")


class DossierSource(DeclarativeBase):
    """Store the original upload's ownership, storage key and integrity metadata."""

    __tablename__ = "dossier_sources"
    __table_args__ = (
        sa.CheckConstraint("byte_size >= 0", name="dossier_sources_size_nonnegative"),
        sa.UniqueConstraint("storage_key", name="dossier_sources_storage_key"),
        {"schema": SCHEMA_WORKFLOW},
    )
    source_id = identity_pk()
    owner_user_id = sa.Column(sa.BigInteger(), _user_fk(), nullable=False)
    source_kind = sa.Column(sa.String(16), nullable=False)
    file_name = sa.Column(sa.String(256), nullable=False)
    storage_key = sa.Column(sa.String(512), nullable=False)
    sha256 = sa.Column(sa.String(64), nullable=False)
    byte_size = sa.Column(sa.BigInteger(), nullable=False)
    extracted_text = sa.Column(sa.Text(), nullable=True)
    created_at = created_at_column()


class WorkflowDraft(DeclarativeBase):
    """Store a user's editable workflow payload with its revision for concurrent editing."""

    __tablename__ = "workflow_drafts"
    __table_args__ = (
        sa.CheckConstraint("revision >= 1", name="workflow_drafts_revision_positive"),
        sa.Index(
            "workflow_drafts_owner_kind_active_idx",
            "owner_user_id",
            "draft_kind",
            unique=True,
            postgresql_where=sa.text("NOT is_closed AND request_id IS NULL AND draft_kind <> 'catalog_batch'"),
        ),
        sa.Index(
            "workflow_drafts_review_active_idx",
            "owner_user_id",
            "request_id",
            unique=True,
            postgresql_where=sa.text("NOT is_closed AND draft_kind = 'review'"),
        ),
        {"schema": SCHEMA_WORKFLOW},
    )
    draft_id = identity_pk()
    owner_user_id = sa.Column(sa.BigInteger(), _user_fk(), nullable=False)
    draft_kind = sa.Column(sa.String(32), nullable=False)
    request_id = sa.Column(sa.BigInteger(), _request_fk(), nullable=True)
    revision = sa.Column(sa.BigInteger(), nullable=False, server_default=sa.text("1"))
    step = sa.Column(sa.String(64), nullable=False)
    payload = sa.Column(JSONB, nullable=False)
    is_closed = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
    created_at = created_at_column()
    updated_at = updated_at_column()


class DossierImport(DeclarativeBase):
    """Track an uploaded dossier through parsing, editing and request submission."""

    __tablename__ = "dossier_imports"
    __table_args__ = (
        sa.CheckConstraint("schema_version >= 1", name="dossier_imports_version_positive"),
        {"schema": SCHEMA_WORKFLOW},
    )
    request_id = sa.Column(sa.BigInteger(), _request_fk(), primary_key=True)
    schema_version = sa.Column(sa.Integer(), nullable=False, server_default=sa.text("1"))
    snapshot = sa.Column(JSONB, nullable=False)
    registration_request_id = sa.Column(sa.BigInteger(), _request_fk(), nullable=True)


class DossierImportSource(DeclarativeBase):
    """Associate an original document with its position in a dossier import."""

    __tablename__ = "dossier_import_sources"
    __table_args__ = ({"schema": SCHEMA_WORKFLOW},)
    request_id = sa.Column(sa.BigInteger(), _request_fk(), primary_key=True)
    source_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_WORKFLOW}.dossier_sources.source_id"), primary_key=True
    )


class ApprovedDossier(DeclarativeBase):
    """Store the reviewed snapshot accepted by a dossier approval."""

    __tablename__ = "approved_dossiers"
    __table_args__ = (
        sa.CheckConstraint("schema_version >= 1", name="approved_dossiers_version_positive"),
        {"schema": SCHEMA_WORKFLOW},
    )
    request_id = sa.Column(sa.BigInteger(), _request_fk(), primary_key=True)
    schema_version = sa.Column(sa.Integer(), nullable=False, server_default=sa.text("1"))
    snapshot = sa.Column(JSONB, nullable=False)


class NotificationOutbox(DeclarativeBase):
    """Queue a durable notification in the same transaction as its originating change."""

    __tablename__ = "notification_outbox"
    __table_args__ = (
        sa.UniqueConstraint("deduplication_key", name="notification_outbox_deduplication_key"),
        sa.CheckConstraint(
            "status IN ('pending', 'processing', 'delivered', 'failed')", name="notification_outbox_status_valid"
        ),
        sa.CheckConstraint("attempts >= 0", name="notification_outbox_attempts_nonnegative"),
        sa.Index("notification_outbox_delivery_idx", "status", "available_at", "outbox_id"),
        {"schema": SCHEMA_WORKFLOW},
    )
    outbox_id = identity_pk()
    recipient_user_id = sa.Column(sa.BigInteger(), _user_fk(), nullable=False)
    request_id = sa.Column(sa.BigInteger(), _request_fk(), nullable=True)
    event_type = sa.Column(sa.String(64), nullable=False)
    payload = sa.Column(JSONB, nullable=False)
    deduplication_key = sa.Column(sa.String(160), nullable=False)
    status = sa.Column(sa.String(16), nullable=False, server_default=sa.text("'pending'"))
    attempts = sa.Column(sa.Integer(), nullable=False, server_default=sa.text("0"))
    available_at = created_at_column()
    locked_until = sa.Column(TIMESTAMP_TZ, nullable=True)
    delivered_at = sa.Column(TIMESTAMP_TZ, nullable=True)
    last_error = sa.Column(sa.Text(), nullable=True)
    created_at = created_at_column()


class RequestPayload(DeclarativeBase):
    """Versioned submitted proposal; accepted effects remain in typed effect tables."""

    __tablename__ = "request_payloads"
    __table_args__ = (
        sa.CheckConstraint("schema_version >= 1", name="request_payloads_version_positive"),
        {"schema": SCHEMA_WORKFLOW},
    )
    request_id = sa.Column(sa.BigInteger(), _request_fk(), primary_key=True)
    schema_version = sa.Column(sa.Integer(), nullable=False, server_default=sa.text("1"))
    snapshot = sa.Column(JSONB, nullable=False)
