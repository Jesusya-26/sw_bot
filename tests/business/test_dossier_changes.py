"""Player proposals are immutable, scoped, and applied only by a reviewer."""

import unittest

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.database import models as db
from sw_bot.modules.workflow.dossier_changes import DossierChangeService
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business import test_workflow as workflow_fixture


class DossierChangeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        workflow_fixture.WorkflowTests.setUp(self)
        self.changes = DossierChangeService(self.operations)
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(db.TelegramUser).values(user_id=4, telegram_id=104))
            connection.execute(sa.insert(db.CharacterWallet).values(character_id=11, balance_ryo=0))
            connection.exec_driver_sql(
                "CREATE TRIGGER test_wallet_apply AFTER INSERT ON wallet_transactions BEGIN "
                "UPDATE character_wallets SET balance_ryo=NEW.balance_after_ryo "
                "WHERE character_id=NEW.character_id; END"
            )

    async def test_player_proposes_own_change_without_a_post_and_only_review_applies_it(self):
        effects = [{"kind": "wallet", "character_id": 11, "amount_ryo": 25}]
        preview = await self.changes.preview_changes(telegram_id=101, character_id=11, effects=effects)
        self.assertEqual(preview[0]["after"], 25)
        request = await self.changes.submit_change(
            telegram_id=101, character_id=11, effects=effects, reason="Награда за событие", submission_key="change-1"
        )
        self.assertEqual(request.status, "pending")
        self.assertEqual(request.payload["effects"], effects)
        with self.manager.engine.connect() as connection:
            self.assertEqual(connection.execute(sa.select(db.CharacterWallet.balance_ryo)).scalar_one(), 0)
        again = await self.changes.submit_change(
            telegram_id=101, character_id=11, effects=effects, reason="Награда за событие", submission_key="change-1"
        )
        self.assertEqual(request.request_id, again.request_id)
        with self.assertRaises(AccessDeniedError):
            await self.service.approve_request(telegram_id=101, request_id=request.request_id)
        await self.service.approve_request(telegram_id=102, request_id=request.request_id)
        await self.service.approve_request(telegram_id=102, request_id=request.request_id)
        with self.manager.engine.connect() as connection:
            self.assertEqual(connection.execute(sa.select(db.CharacterWallet.balance_ryo)).scalar_one(), 25)
            self.assertEqual(
                connection.execute(sa.select(sa.func.count()).select_from(db.WalletTransaction)).scalar_one(), 1
            )

    async def test_proposal_cannot_target_another_character_or_skip_the_reason(self):
        for effects, reason in (
            ([{"kind": "wallet", "character_id": 12, "amount_ryo": 1}], "Правка"),
            ([{"kind": "wallet", "character_id": 11, "amount_ryo": 1}], " "),
        ):
            with self.subTest(effects=effects), self.assertRaises(ApplicationValidationError):
                await self.changes.submit_change(telegram_id=101, character_id=11, effects=effects, reason=reason)
        with self.assertRaises(AccessDeniedError):
            await self.changes.preview_changes(telegram_id=104, character_id=11, effects=[])

    async def test_accepted_post_can_be_a_basis_without_resubmitting_the_post(self):
        post = await self.service.submit_post(
            telegram_id=101, character_id=11, url="https://example.org/basis", post_type="solo"
        )
        await self.service.approve_request(telegram_id=102, request_id=post.request_id)
        with self.manager.engine.connect() as connection:
            post_id = connection.execute(sa.select(db.CharacterPost.post_id)).scalar_one()
        request = await self.changes.submit_change(
            telegram_id=101,
            character_id=11,
            effects=[{"kind": "wallet", "character_id": 11, "amount_ryo": 5}],
            reason="Дополнительная награда",
            basis_post_id=post_id,
        )
        self.assertEqual(request.payload["basis_post_id"], post_id)
        self.assertEqual(request.payload["basis_url"], "https://example.org/basis")
        await self.service.approve_request(telegram_id=102, request_id=request.request_id)
        with self.manager.engine.connect() as connection:
            self.assertEqual(
                connection.execute(sa.select(sa.func.count()).select_from(db.CharacterPost)).scalar_one(), 1
            )

    async def test_reviewer_changes_do_not_mutate_the_submitted_proposal(self):
        request = await self.changes.submit_change(
            telegram_id=101,
            character_id=11,
            effects=[{"kind": "wallet", "character_id": 11, "amount_ryo": 25}],
            reason="Событие",
        )
        review = await self.service.get_review_card(telegram_id=102, request_id=request.request_id)
        await self.service.save_review_draft(
            telegram_id=102,
            request_id=request.request_id,
            expected_version=review.version,
            effects=[{"kind": "wallet", "character_id": 11, "amount_ryo": 10}],
        )
        await self.service.approve_request(telegram_id=102, request_id=request.request_id)
        final = await self.service.get_request(telegram_id=101, request_id=request.request_id)
        self.assertEqual(final.payload["effects"][0]["amount_ryo"], 25)
        self.assertEqual(final.effects[0]["amount_ryo"], 10)

    async def test_new_post_and_requested_changes_are_one_reviewed_operation(self):
        request = await self.service.submit_post(
            telegram_id=101,
            character_id=11,
            url="https://example.org/reward",
            post_type="solo",
            requested_changes=[{"kind": "wallet", "character_id": 11, "amount_ryo": 12}],
        )
        self.assertEqual(request.payload["effects"][0]["amount_ryo"], 12)
        review = await self.service.get_review_card(telegram_id=102, request_id=request.request_id)
        self.assertEqual(review.effects[0]["amount_ryo"], 12)
        await self.service.approve_request(telegram_id=102, request_id=request.request_id)
        with self.manager.engine.connect() as connection:
            self.assertEqual(connection.execute(sa.select(db.CharacterWallet.balance_ryo)).scalar_one(), 12)
            self.assertEqual(
                connection.execute(sa.select(sa.func.count()).select_from(db.CharacterPost)).scalar_one(), 1
            )
