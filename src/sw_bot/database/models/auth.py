# pylint: disable=too-few-public-methods
"""Authentication and simple village administration ORM models."""

import sqlalchemy as sa

from sw_bot.database.base import DeclarativeBase
from sw_bot.database.models._shared import (
    SCHEMA_AUTH,
    SCHEMA_VILLAGES,
    created_at_column,
    identity_pk,
    updated_at_column,
)

__all__ = ["TelegramUser", "VillageAdmin"]


class TelegramUser(DeclarativeBase):
    """Telegram account. Every account is a player; superadmins are marked directly."""

    __tablename__ = "telegram_users"
    __table_args__ = (
        sa.UniqueConstraint("telegram_id", name="telegram_users_telegram_id_key"),
        {"schema": SCHEMA_AUTH},
    )

    user_id = identity_pk()
    telegram_id = sa.Column(sa.BigInteger(), nullable=False)
    username = sa.Column(sa.String(64), nullable=True)
    first_name = sa.Column(sa.String(128), nullable=True)
    last_name = sa.Column(sa.String(128), nullable=True)
    is_blocked = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
    is_superadmin = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
    is_questionnaire_reviewer = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
    is_presentation_mode = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
    created_at = created_at_column()
    updated_at = updated_at_column()


class VillageAdmin(DeclarativeBase):
    """Assigns a user as administrator of a concrete village."""

    __tablename__ = "village_admins"
    __table_args__ = ({"schema": SCHEMA_AUTH},)

    user_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(f"{SCHEMA_AUTH}.telegram_users.user_id", ondelete="CASCADE"),
        primary_key=True,
    )
    village_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(f"{SCHEMA_VILLAGES}.villages.village_id", ondelete="CASCADE"),
        primary_key=True,
    )
    assigned_at = created_at_column()
