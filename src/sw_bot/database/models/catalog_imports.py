# pylint: disable=too-few-public-methods
"""Immutable source evidence and explicit bindings for imported catalog entries."""

import sqlalchemy as sa

from sw_bot.database.base import DeclarativeBase
from sw_bot.database.models._shared import (
    JSONB,
    SCHEMA_CORE,
    SCHEMA_INVENTORY,
    SCHEMA_WORKFLOW,
    created_at_column,
    identity_pk,
)

__all__ = ["CatalogSourceDocument", "CatalogEntryOrigin"]


class CatalogSourceDocument(DeclarativeBase):
    """Identify a catalog import source by its origin and content fingerprint."""

    __tablename__ = "catalog_source_documents"
    __table_args__ = (
        sa.UniqueConstraint("source_sha256", name="catalog_source_documents_source_sha256_key"),
        sa.CheckConstraint("source_sha256 ~ '^[0-9a-f]{64}$'", name="catalog_source_documents_sha256_valid").ddl_if(
            dialect="postgresql"
        ),
        sa.CheckConstraint("jsonb_typeof(payload) = 'object'", name="catalog_source_documents_payload_object").ddl_if(
            dialect="postgresql"
        ),
        {"schema": SCHEMA_WORKFLOW},
    )

    source_document_id = identity_pk()
    source_sha256 = sa.Column(sa.String(64), nullable=False)
    payload = sa.Column(JSONB, nullable=False)
    created_at = created_at_column()


class CatalogEntryOrigin(DeclarativeBase):
    """Associate a parsed source entry with the catalog record created or matched during import."""

    __tablename__ = "catalog_entry_origins"
    __table_args__ = (
        sa.CheckConstraint("kind IN ('item_template', 'social_technique')", name="catalog_entry_origins_kind_valid"),
        sa.CheckConstraint(
            "(kind = 'item_template' AND item_template_id IS NOT NULL AND social_technique_id IS NULL) OR "
            "(kind = 'social_technique' AND social_technique_id IS NOT NULL AND item_template_id IS NULL)",
            name="catalog_entry_origins_target_matches_kind",
        ),
        sa.CheckConstraint("candidate_sha256 ~ '^[0-9a-f]{64}$'", name="catalog_entry_origins_sha256_valid").ddl_if(
            dialect="postgresql"
        ),
        sa.CheckConstraint("jsonb_typeof(candidate) = 'object'", name="catalog_entry_origins_candidate_object").ddl_if(
            dialect="postgresql"
        ),
        sa.CheckConstraint(
            "jsonb_typeof(target_snapshot) = 'object'", name="catalog_entry_origins_target_snapshot_object"
        ).ddl_if(dialect="postgresql"),
        sa.CheckConstraint(
            "jsonb_typeof(resolution) = 'object'", name="catalog_entry_origins_resolution_object"
        ).ddl_if(dialect="postgresql"),
        {"schema": SCHEMA_WORKFLOW},
    )

    code = sa.Column(sa.String(64), primary_key=True)
    kind = sa.Column(sa.String(24), nullable=False)
    source_document_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(
            f"{SCHEMA_WORKFLOW}.catalog_source_documents.source_document_id",
            name="catalog_entry_origins_source_document_fk",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    item_template_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(
            f"{SCHEMA_INVENTORY}.item_templates.item_template_id",
            name="catalog_entry_origins_item_template_fk",
            ondelete="RESTRICT",
        ),
        nullable=True,
    )
    social_technique_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(
            f"{SCHEMA_CORE}.social_techniques.social_technique_id",
            name="catalog_entry_origins_social_technique_fk",
            ondelete="RESTRICT",
        ),
        nullable=True,
    )
    candidate_sha256 = sa.Column(sa.String(64), nullable=False)
    candidate = sa.Column(JSONB, nullable=False)
    target_snapshot = sa.Column(JSONB, nullable=False)
    resolution = sa.Column(JSONB, nullable=False)
    created_at = created_at_column()
