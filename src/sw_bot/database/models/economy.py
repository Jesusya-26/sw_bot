# pylint: disable=too-few-public-methods
"""Immutable character-wallet ledger; PostgreSQL applies each movement atomically."""

import sqlalchemy as sa

from sw_bot.database.base import DeclarativeBase
from sw_bot.database.models._shared import SCHEMA_AUTH, SCHEMA_CORE, SCHEMA_WORKFLOW, created_at_column, identity_pk


class WalletTransaction(DeclarativeBase):
    """Record a signed wallet change and its reason, preserving the resulting balance for audit."""

    __tablename__ = "wallet_transactions"
    __table_args__ = (
        sa.CheckConstraint(
            "balance_before_ryo >= 0 AND balance_after_ryo >= 0", name="wallet_transactions_balances_nonnegative"
        ),
        sa.CheckConstraint(
            "balance_after_ryo = balance_before_ryo + amount_ryo", name="wallet_transactions_balance_valid"
        ),
        sa.CheckConstraint(
            "(storage_balance_before_ryo IS NULL AND storage_balance_after_ryo IS NULL) OR "
            "(storage_balance_before_ryo IS NOT NULL AND storage_balance_after_ryo IS NOT NULL AND "
            "storage_balance_before_ryo >= 0 AND storage_balance_after_ryo >= 0 AND amount_ryo <> 0 AND "
            "storage_balance_after_ryo - storage_balance_before_ryo = -amount_ryo AND "
            "source_request_id IS NULL AND source_effect_id IS NULL)",
            name="wallet_transactions_storage_transfer_valid",
        ),
        sa.UniqueConstraint("operation_key", name="wallet_transactions_operation_key"),
        sa.UniqueConstraint("source_effect_id", name="wallet_transactions_source_effect_key"),
        sa.Index("wallet_transactions_character_created_idx", "character_id", "created_at"),
        {"schema": SCHEMA_CORE},
    )
    wallet_transaction_id = identity_pk()
    character_id = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id"), nullable=False)
    amount_ryo = sa.Column(sa.BigInteger(), nullable=False)
    balance_before_ryo = sa.Column(sa.BigInteger(), nullable=False)
    balance_after_ryo = sa.Column(sa.BigInteger(), nullable=False)
    storage_balance_before_ryo = sa.Column(sa.BigInteger(), nullable=True)
    storage_balance_after_ryo = sa.Column(sa.BigInteger(), nullable=True)
    source_request_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_WORKFLOW}.requests.request_id"), nullable=True
    )
    source_effect_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(f"{SCHEMA_WORKFLOW}.request_wallet_effects.request_wallet_effect_id"),
        nullable=True,
    )
    operation_key = sa.Column(sa.String(160), nullable=False)
    description = sa.Column(sa.Text(), nullable=False)
    created_by = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_AUTH}.telegram_users.user_id"), nullable=False)
    created_at = created_at_column()
