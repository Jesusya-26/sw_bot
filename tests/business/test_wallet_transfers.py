"""Verify that carried and stored funds move together and retries never duplicate a transfer."""

import unittest
from datetime import timedelta

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.modules.economy.wallet_transfers import WalletTransfers
from sw_bot.modules.workflow.storage import utcnow
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business.storage import SqlManager


class WalletTransfersTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store = SqlManager()
        self.addCleanup(self.store.engine.dispose)
        self.transfers = WalletTransfers(OperationFactory(self.store))
        with self.store.engine.begin() as connection:
            connection.execute(
                sa.insert(db.TelegramUser),
                [
                    {"user_id": 1, "telegram_id": 1101, "is_superadmin": False},
                    {"user_id": 2, "telegram_id": 1102, "is_superadmin": True},
                ],
            )
            connection.execute(
                sa.insert(db.ShinobipassMembership).values(
                    user_id=1,
                    expires_at=utcnow() + timedelta(days=1),
                )
            )
            connection.execute(
                sa.insert(db.Character).values(
                    character_id=10,
                    user_id=1,
                    name="Владелец",
                    status="active",
                )
            )
            connection.execute(sa.insert(db.CharacterWallet).values(character_id=10, balance_ryo=100))

    def transfer(self, *, amount=25, direction="deposit", key="send-one", telegram_id=1101):
        return self.transfers.transfer(
            telegram_id=telegram_id,
            character_id=10,
            direction=direction,
            amount_ryo=amount,
            submission_key=key,
        )

    async def test_round_trip_has_one_ledger_entry_per_unique_transfer(self):
        self.assertEqual(await self.transfer(), {"carried": "75", "storage": "25"})
        self.assertEqual(await self.transfer(), {"carried": "75", "storage": "25"})
        self.assertEqual(
            await self.transfer(amount=12, direction="withdraw", key="send-two"),
            {"carried": "87", "storage": "13"},
        )
        self.assertEqual(await self.transfer(), {"carried": "87", "storage": "13"})
        with self.store.engine.connect() as connection:
            entries = (
                connection.execute(sa.select(db.WalletTransaction).order_by(db.WalletTransaction.wallet_transaction_id))
                .mappings()
                .all()
            )
            self.assertEqual([row["amount_ryo"] for row in entries], [-25, 12])
            self.assertEqual([row["storage_balance_after_ryo"] for row in entries], [25, 13])

    async def test_insufficient_balance_and_non_owner_leave_ledger_untouched(self):
        with self.assertRaises(AccessDeniedError):
            await self.transfer(telegram_id=1102)
        with self.assertRaises(ApplicationValidationError):
            await self.transfer(amount=101)
        with self.assertRaises(ApplicationValidationError):
            await self.transfer(direction="withdraw")
        with self.store.engine.connect() as connection:
            self.assertIsNone(connection.scalar(sa.select(db.WalletTransaction.wallet_transaction_id)))
        await self.transfer()
        with self.assertRaises(ConflictError):
            await self.transfer(direction="withdraw")
