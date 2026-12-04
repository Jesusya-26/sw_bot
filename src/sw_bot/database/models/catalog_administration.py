"""Append-only history of explicit changes to shared game definitions."""

# Declarative models describe persisted records rather than behavior.
# pylint: disable=too-few-public-methods

import sqlalchemy as sa

from sw_bot.database.base import DeclarativeBase
from sw_bot.database.models._shared import (
    JSONB,
    SCHEMA_AUTH,
    SCHEMA_CORE,
    SCHEMA_WORKFLOW,
    created_at_column,
    identity_pk,
)


class CatalogChange(DeclarativeBase):
    """Keep the before and after aggregate independently of mutable catalog rows."""

    __tablename__ = "catalog_changes"
    __table_args__ = (
        sa.CheckConstraint(
            "kind IN ('combat','social','item','clan','element','feature')", name="catalog_changes_kind_valid"
        ),
        sa.Index("catalog_changes_target_idx", "kind", "entry_id", "catalog_change_id"),
        {"schema": SCHEMA_WORKFLOW},
    )

    catalog_change_id = identity_pk()
    actor_user_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_AUTH}.telegram_users.user_id"), nullable=False)
    kind = sa.Column(sa.String(16), nullable=False)
    entry_id = sa.Column(sa.BigInteger(), nullable=False)
    before = sa.Column(JSONB, nullable=True)
    after = sa.Column(JSONB, nullable=False)
    source_batch_id = sa.Column(sa.BigInteger(), nullable=True)
    created_at = created_at_column()


class LineageCatalogOrigin(DeclarativeBase):
    """Bind a reviewed source version to its exact imported clan or genome state."""

    __tablename__ = "lineage_catalog_origins"
    __table_args__ = (
        sa.UniqueConstraint("source_document_id", "code", name="lineage_catalog_origins_source_code_key"),
        sa.CheckConstraint(
            "(clan_id IS NOT NULL AND element_id IS NULL) OR (clan_id IS NULL AND element_id IS NOT NULL)",
            name="lineage_catalog_origins_one_target",
        ),
        {"schema": SCHEMA_WORKFLOW},
    )

    lineage_catalog_origin_id = identity_pk()
    source_document_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(f"{SCHEMA_WORKFLOW}.catalog_source_documents.source_document_id", ondelete="RESTRICT"),
        nullable=False,
    )
    code = sa.Column(sa.String(64), nullable=False)
    clan_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.clans.clan_id", ondelete="RESTRICT"), nullable=True
    )
    element_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.elements.element_id", ondelete="RESTRICT"), nullable=True
    )
    candidate_sha256 = sa.Column(sa.String(64), nullable=False)
    target_snapshot = sa.Column(JSONB, nullable=False)
    created_at = created_at_column()
