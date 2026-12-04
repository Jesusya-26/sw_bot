# pylint: disable=too-few-public-methods
"""Readable village documents and organization reference material."""

import sqlalchemy as sa

from sw_bot.database.base import DeclarativeBase
from sw_bot.database.models._shared import SCHEMA_VILLAGES, identity_pk


class VillageDocument(DeclarativeBase):
    """Store a village document's title and content for display under village access rules."""

    __tablename__ = "village_documents"
    __table_args__ = (
        sa.UniqueConstraint("village_id", "import_key", name="village_documents_village_import_key"),
        sa.CheckConstraint("kind IN ('document','organization','note')", name="village_documents_kind_valid"),
        {"schema": SCHEMA_VILLAGES},
    )

    village_document_id = identity_pk()
    village_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_VILLAGES}.villages.village_id", ondelete="CASCADE"), nullable=False
    )
    import_key = sa.Column(sa.String(256), nullable=False)
    title = sa.Column(sa.String(256), nullable=False)
    kind = sa.Column(sa.String(16), nullable=False)
    body = sa.Column(sa.Text(), nullable=True)
    source_url = sa.Column(sa.String(1024), nullable=True)
    is_private = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
