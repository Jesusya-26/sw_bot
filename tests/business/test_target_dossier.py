"""Round-trip and moderation checks for importing an owner's desired dossier."""

import unittest
from datetime import datetime, timezone

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.database import models as db
from sw_bot.modules.conversations.service import ConversationService
from sw_bot.modules.workflow.dossier_changes import DossierChangeService
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business import test_dossier_changes as changes_fixture


class TargetDossierTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        changes_fixture.DossierChangeTests.setUp(self)
        self.changes = DossierChangeService(self.operations)

    async def preview(self, text):
        return await self.changes.preview_target(telegram_id=101, character_id=11, text=text)

    async def submit(self, text, preview):
        return await self.changes.submit_target(
            telegram_id=101,
            character_id=11,
            text=text,
            proof=preview["proof"],
            reason="Уточнение досье",
            submission_key="target-1",
        )

    async def test_export_round_trip_then_edit_two_sections_and_approve_once(self):
        original = await self.changes.get_target_text(telegram_id=101, character_id=11)
        self.assertFalse((await self.preview(original))["changes"])
        desired = original.replace("Имя: Куби", "Имя: Мэй").replace("Баланс: 0", "Баланс: 25")
        preview = await self.preview(desired)
        self.assertEqual({row["effect"]["kind"] for row in preview["changes"]}, {"profile", "wallet"})
        request = await self.submit(desired, preview)
        self.assertTrue(request.payload["target_dossier"])
        self.assertEqual((await self.submit(desired, preview)).request_id, request.request_id)
        with self.manager.engine.connect() as conn:
            self.assertEqual(conn.scalar(sa.select(db.Character.name)), "Куби")
        await self.service.approve_request(telegram_id=102, request_id=request.request_id)
        with self.manager.engine.connect() as conn:
            self.assertEqual(conn.scalar(sa.select(db.Character.name)), "Мэй")
            self.assertEqual(conn.scalar(sa.select(db.CharacterWallet.balance_ryo)), 25)

    async def test_plain_labelled_target_and_stale_submission(self):
        source = "Досье ниндзя\nИмя: Куби\nВозраст: 23"
        preview = await self.preview(source)
        self.assertEqual([e["field"] for e in preview["effects"]], ["age"])
        with self.manager.engine.begin() as conn:
            conn.execute(sa.update(db.Character).values(age=18))
        with self.assertRaises(ConflictError):
            await self.submit(source, preview)

    async def test_editable_template_round_trips_nullable_and_sealed_technique_statuses(self):
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(db.SocialTechnique).values(social_technique_id=12, name="Уборка"))
            connection.execute(
                sa.insert(db.CharacterSocialTechnique).values(character_id=11, social_technique_id=12, status=None)
            )
            connection.execute(
                sa.insert(db.CombatTechnique).values(
                    combat_technique_id=13, name="Печать", rank="E", access_reviewed=True
                )
            )
            connection.execute(
                sa.insert(db.CharacterCombatTechnique).values(
                    character_id=11, combat_technique_id=13, status="sealed", training_posts=2
                )
            )
        source = await self.changes.get_target_text(telegram_id=101, character_id=11)
        self.assertIn("#12 Уборка", source)
        self.assertIn("#13 Печать | Запечатана | 2", source)
        self.assertEqual((await self.preview(source))["changes"], [])

    async def test_target_removal_cannot_remove_a_regranted_element(self):
        membership = {
            "character_id": 11,
            "element_id": 31,
            "acquired_at": datetime(2026, 8, 1, tzinfo=timezone.utc),
        }
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.Element).values(element_id=31, code="fire", name="Огонь", kind="basic_element")
            )
            connection.execute(sa.insert(db.CharacterElement).values(**membership))
        source = "[Стихии]\n—"
        request = await self.submit(source, await self.preview(source))
        with self.manager.engine.begin() as connection:
            connection.execute(sa.delete(db.CharacterElement).where(db.CharacterElement.element_id == 31))
            connection.execute(
                sa.insert(db.CharacterElement).values(
                    **{**membership, "acquired_at": datetime(2026, 8, 2, tzinfo=timezone.utc), "grant_type": "approved"}
                )
            )
        with self.assertRaises(ConflictError):
            await self.service.approve_request(telegram_id=102, request_id=request.request_id)

    async def test_approval_rejects_an_absolute_balance_calculated_before_a_new_transaction(self):
        source = "[Кошелёк]\nБаланс: 25"
        request = await self.submit(source, await self.preview(source))
        with self.manager.engine.begin() as conn:
            conn.execute(
                sa.update(db.CharacterWallet).where(db.CharacterWallet.character_id == 11).values(balance_ryo=5)
            )
        card = await self.service.get_review_card(telegram_id=102, request_id=request.request_id)
        self.assertFalse(card.can_approve)
        self.assertTrue(any("пересчитать" in issue for issue in card.issues))
        with self.assertRaises(ConflictError):
            await self.service.approve_request(telegram_id=102, request_id=request.request_id)

    async def test_advancing_the_telegram_draft_prevents_a_stale_confirmation_from_creating_a_request(self):
        source = "Возраст: 23"
        preview = await self.preview(source)
        conversations = ConversationService(self.operations)
        payload = {"mode": "target", "character_id": 11, "target_text": source}
        old = await conversations.set(telegram_id=101, step="adjust_confirm", payload=payload)
        new = await conversations.set(
            telegram_id=101, step="target_input", payload=payload, expected_revision=old.revision
        )
        with self.assertRaises(ConflictError):
            await self.changes.submit_target(
                telegram_id=101,
                character_id=11,
                text=source,
                proof=preview["proof"],
                reason="Уточнение возраста",
                telegram_draft=(old.draft_id, old.revision),
            )
        self.assertEqual(await conversations.get(telegram_id=101), new)
        self.assertEqual(await self.service.list_my_requests(telegram_id=101), [])

    async def test_malformed_or_unauthorized_target_cannot_partially_succeed(self):
        for source in [
            "Возраст: 23\nНеизвестно: 99",
            "Возраст: 23\nВозраст: 44",
            "[Кошелёк]\nБаланс: 50\n[Боевые техники]",
            "Возраст: 23\nРанг: Каге",
        ]:
            with self.subTest(source=source), self.assertRaises(ApplicationValidationError):
                await self.preview(source)
        with self.assertRaises(AccessDeniedError):
            await self.changes.preview_target(telegram_id=103, character_id=11, text="Имя: Мэй")
