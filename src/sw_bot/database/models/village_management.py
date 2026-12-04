"""Registered village rosters and immutable native administration history."""

# Declarative records carry persistence fields rather than methods.
# pylint: disable=too-few-public-methods

import sqlalchemy as sa

from sw_bot.database.base import DeclarativeBase
from sw_bot.database.models._shared import (
    JSONB,
    SCHEMA_AUTH,
    SCHEMA_CORE,
    SCHEMA_VILLAGES,
    created_at_column,
    identity_pk,
)


class BuildingStaff(DeclarativeBase):
    """Associate a registered character with an operational building and their role there."""

    __tablename__ = "building_staff"
    __table_args__ = ({"schema": SCHEMA_VILLAGES},)

    village_building_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(f"{SCHEMA_VILLAGES}.village_buildings.village_building_id", ondelete="CASCADE"),
        primary_key=True,
    )
    character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id", ondelete="CASCADE"), primary_key=True
    )
    role = sa.Column(sa.String(128), nullable=True)
    joined_at = created_at_column()


class OrganizationMember(DeclarativeBase):
    """Associate a registered character with a village organization and their role there."""

    __tablename__ = "organization_members"
    __table_args__ = ({"schema": SCHEMA_VILLAGES},)

    village_document_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(f"{SCHEMA_VILLAGES}.village_documents.village_document_id", ondelete="CASCADE"),
        primary_key=True,
    )
    character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id", ondelete="CASCADE"), primary_key=True
    )
    role = sa.Column(sa.String(128), nullable=True)
    joined_at = created_at_column()


class VillageChange(DeclarativeBase):
    """Record an administrative village change with the actor and affected state."""

    __tablename__ = "village_changes"
    __table_args__ = (
        sa.UniqueConstraint("actor_user_id", "submission_key", name="village_changes_actor_submission_key"),
        sa.CheckConstraint(
            "section IN ('profile','buildings','teams','documents','organizations','awareness','treasury')",
            name="village_changes_section_valid",
        ),
        sa.Index("village_changes_village_created_idx", "village_id", "created_at"),
        {"schema": SCHEMA_VILLAGES},
    )

    village_change_id = identity_pk()
    actor_user_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_AUTH}.telegram_users.user_id"), nullable=False)
    village_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_VILLAGES}.villages.village_id"), nullable=False)
    section = sa.Column(sa.String(16), nullable=False)
    entry_id = sa.Column(sa.BigInteger(), nullable=False)
    before = sa.Column(JSONB, nullable=True)
    after = sa.Column(JSONB, nullable=False)
    submission_key = sa.Column(sa.String(96), nullable=False)
    request_digest = sa.Column(sa.String(64), nullable=False)
    result = sa.Column(JSONB, nullable=False)
    reason = sa.Column(sa.Text(), nullable=True)
    created_at = created_at_column()
