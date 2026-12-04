"""Move ryo between a character's carried wallet and storage through one ledger."""

import sqlalchemy as sa
from alembic import op

revision = "e31caa910f24"
down_revision = "c2a8f430ed16"
branch_labels = None
depends_on = None

SCHEMA = "shinobi"
WALLETS = "character_wallets"
LEDGER = "wallet_transactions"
STORAGE = "storage_balance_ryo"
BEFORE = "storage_balance_before_ryo"
AFTER = "storage_balance_after_ryo"
BALANCE_CHECK = "character_wallets_storage_nonnegative"
TRANSFER_CHECK = "wallet_transactions_storage_transfer_valid"
REQUEST_EFFECTS = "request_wallet_effects"
EXPECTED_BALANCE = "expected_balance_ryo"

GUARD = """CREATE OR REPLACE FUNCTION shinobi.guard_direct_wallet_update() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'wallets with accounting history cannot be deleted';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.balance_ryo <> 0 THEN RAISE EXCEPTION 'opening wallet balance must use a ledger entry'; END IF;
    ELSIF NEW.balance_ryo IS DISTINCT FROM OLD.balance_ryo AND
        COALESCE(current_setting('sw_bot.wallet_write', true), 'off') <> 'on' THEN
        RAISE EXCEPTION 'wallet balance can only be changed by a wallet transaction';
    END IF;
    RETURN NEW;
END $$"""

APPLY = """CREATE OR REPLACE FUNCTION shinobi.apply_wallet_transaction() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE current_balance bigint; resulting_balance bigint;
BEGIN
    SELECT balance_ryo INTO current_balance FROM shinobi.character_wallets
    WHERE character_id = NEW.character_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'wallet does not exist'; END IF;
    resulting_balance := current_balance + NEW.amount_ryo;
    IF resulting_balance < 0 THEN RAISE EXCEPTION 'wallet balance cannot become negative'; END IF;
    IF NEW.source_effect_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM workflow.request_wallet_effects e WHERE e.request_wallet_effect_id = NEW.source_effect_id
        AND e.request_id = NEW.source_request_id AND e.character_id = NEW.character_id AND e.amount_ryo = NEW.amount_ryo
    ) THEN RAISE EXCEPTION 'wallet transaction effect does not match'; END IF;
    NEW.balance_before_ryo := current_balance;
    NEW.balance_after_ryo := resulting_balance;
    PERFORM set_config('sw_bot.wallet_write', 'on', true);
    UPDATE shinobi.character_wallets SET balance_ryo=resulting_balance, updated_at=now() WHERE character_id=NEW.character_id;
    PERFORM set_config('sw_bot.wallet_write', 'off', true);
    RETURN NEW;
END $$"""


def upgrade():
    """Keep opening balances and all previously recorded ledger entries valid."""
    op.add_column(
        WALLETS, sa.Column(STORAGE, sa.BigInteger(), nullable=False, server_default=sa.text("0")), schema=SCHEMA
    )
    op.add_column(LEDGER, sa.Column(BEFORE, sa.BigInteger()), schema=SCHEMA)
    op.add_column(LEDGER, sa.Column(AFTER, sa.BigInteger()), schema=SCHEMA)
    op.add_column(REQUEST_EFFECTS, sa.Column(EXPECTED_BALANCE, sa.BigInteger()), schema="workflow")
    op.create_check_constraint(BALANCE_CHECK, WALLETS, "storage_balance_ryo >= 0", schema=SCHEMA)
    op.create_check_constraint(
        TRANSFER_CHECK,
        LEDGER,
        "(storage_balance_before_ryo IS NULL AND storage_balance_after_ryo IS NULL) OR "
        "(storage_balance_before_ryo IS NOT NULL AND storage_balance_after_ryo IS NOT NULL AND "
        "storage_balance_before_ryo >= 0 AND storage_balance_after_ryo >= 0 AND amount_ryo <> 0 AND "
        "storage_balance_after_ryo - storage_balance_before_ryo = -amount_ryo AND "
        "source_request_id IS NULL AND source_effect_id IS NULL)",
        schema=SCHEMA,
    )
    op.execute(
        GUARD.replace(
            "IF NEW.balance_ryo <> 0 THEN", "IF NEW.balance_ryo <> 0 OR NEW.storage_balance_ryo <> 0 THEN"
        ).replace(
            "ELSIF NEW.balance_ryo IS DISTINCT FROM OLD.balance_ryo AND",
            "ELSIF (NEW.balance_ryo IS DISTINCT FROM OLD.balance_ryo OR "
            "NEW.storage_balance_ryo IS DISTINCT FROM OLD.storage_balance_ryo) AND",
        )
    )
    op.execute(
        APPLY.replace("resulting_balance bigint;", "resulting_balance bigint; stored bigint;")
        .replace(
            "SELECT balance_ryo INTO current_balance",
            "SELECT balance_ryo, storage_balance_ryo INTO current_balance, stored",
        )
        .replace(
            "    NEW.balance_before_ryo := current_balance;",
            """    IF NEW.storage_balance_before_ryo IS NOT NULL OR NEW.storage_balance_after_ryo IS NOT NULL THEN
        NEW.storage_balance_before_ryo := stored;
        stored := stored - NEW.amount_ryo;
        IF stored < 0 THEN RAISE EXCEPTION 'stored balance cannot become negative'; END IF;
        NEW.storage_balance_after_ryo := stored;
    END IF;
    NEW.balance_before_ryo := current_balance;""",
        )
        .replace(
            "SET balance_ryo=resulting_balance, updated_at",
            "SET balance_ryo=resulting_balance, storage_balance_ryo=stored, updated_at",
        )
    )


def downgrade():
    """Keep a populated storage account and its ledger evidence intact."""
    op.execute(
        """DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM shinobi.wallet_transactions WHERE storage_balance_before_ryo IS NOT NULL) THEN
            RAISE EXCEPTION 'Cannot remove storage transfer history';
        END IF;
        END $$"""
    )
    op.execute(APPLY)
    op.execute(GUARD)
    op.drop_constraint(TRANSFER_CHECK, LEDGER, type_="check", schema=SCHEMA)
    op.drop_constraint(BALANCE_CHECK, WALLETS, type_="check", schema=SCHEMA)
    op.drop_column(LEDGER, AFTER, schema=SCHEMA)
    op.drop_column(LEDGER, BEFORE, schema=SCHEMA)
    op.drop_column(WALLETS, STORAGE, schema=SCHEMA)
    op.drop_column(REQUEST_EFFECTS, EXPECTED_BALANCE, schema="workflow")
