"""Keep unfinished changes recoverable and technique variants distinguishable."""

import unittest
from copy import deepcopy
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.bootstrap.services import ApplicationServices
from sw_bot.database import models as db
from sw_bot.interfaces.telegram.handlers import application, forms
from sw_bot.interfaces.telegram.handlers.form_common import named_effect
from sw_bot.interfaces.telegram.handlers.form_effects import effect_question
from tests.business.storage import SqlManager
from tests.telegram import test_character_change_journey as character_fixture
from tests.telegram import test_mission_journey as mission_fixture


class ProposalRecoveryTests(unittest.IsolatedAsyncioTestCase):
    manager: SqlManager
    services: ApplicationServices
    message: SimpleNamespace
    buttons = character_fixture.CharacterChangeJourneyTests.buttons

    def setUp(self):
        character_fixture.CharacterChangeJourneyTests.setUp(self)
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.CharacterPost).values(
                    post_id=23,
                    character_id=11,
                    post_type="solo",
                    url="https://example.org/basis",
                    normalized_url="https://example.org/basis",
                    posted_at=datetime.now(timezone.utc),
                    status="approved",
                )
            )

    async def choose(self, label, telegram_id=101):
        self.assertIn(label, [button.text for button in self.buttons()])
        button = next(button for button in self.buttons() if button.text == label)
        _, action, *parts = button.callback_data.split(":")
        await forms.handle_form_callback(self.message, self.services, telegram_id, action, parts)

    async def enter(self, text, telegram_id=101):
        state = await self.services.conversations.get(telegram_id=telegram_id)
        self.message.text = text
        await forms.handle_form_message(self.message, self.services, telegram_id, state)

    async def proposal(self, telegram_id=101):
        payload = {
            "character_id": 11,
            "mode": "proposal",
            "change_input": "message",
            "effects": [{"kind": "wallet", "character_id": 11, "amount_ryo": 9}],
            "basis_url": "https://example.org/basis",
            "basis_post_id": 23,
            "recipient_user_ids": [2],
            "recipient_labels": ["Администратор"],
        }
        await self.services.conversations.set(telegram_id=telegram_id, step="change_idle", payload=payload)
        await forms.handle_form_callback(self.message, self.services, telegram_id, "changes", ["11"])
        await self.choose("Заполнить по кнопкам", telegram_id)
        return deepcopy(payload)

    def assert_proposal(self, state, original):
        self.assertIsNotNone(state)
        self.assertEqual(state.payload["mode"], "proposal")
        for field in ("effects", "basis_url", "basis_post_id", "recipient_user_ids", "recipient_labels"):
            self.assertEqual(state.payload[field], original[field])

    async def test_back_from_profile_and_status_restores_the_original_proposal(self):
        for label, telegram_id in (("Анкета", 101), ("Ранг, клан и статус", 102)):
            with self.subTest(editor=label):
                original = await self.proposal(telegram_id)
                await self.choose(label, telegram_id)
                await self.choose("К изменениям досье", telegram_id)
                self.assert_proposal(await self.services.conversations.get(telegram_id=telegram_id), original)

    async def test_cancel_from_profile_text_and_status_catalog_restores_the_proposal(self):
        for label, field, telegram_id in (("Анкета", "Имя", 101), ("Ранг, клан и статус", "Ранг", 102)):
            with self.subTest(editor=label):
                original = await self.proposal(telegram_id)
                await self.choose(label, telegram_id)
                await self.choose(field, telegram_id)
                state = await self.services.conversations.get(telegram_id=telegram_id)
                self.message.chat = SimpleNamespace(type="private", id=telegram_id)
                query = SimpleNamespace(
                    message=self.message,
                    from_user=SimpleNamespace(id=telegram_id),
                    data=f"sw:reset:{state.draft_id}:{state.revision}",
                    answer=AsyncMock(),
                )
                await application.on_callback(query, self.services)
                self.assertIsNone(await self.services.conversations.get(telegram_id=telegram_id))
                saved = await self.services.conversations.get_character_draft(
                    telegram_id=telegram_id, character_id=11, mode="proposal"
                )
                self.assert_proposal(saved, original)

    async def test_profile_submission_preserves_proposal_with_a_fresh_submission_identity(self):
        original = await self.proposal()
        await self.choose("Анкета")
        await self.choose("Имя")
        await self.enter("Новое имя")
        await self.choose("Предпросмотр и отправка")
        submitted = await self.services.conversations.get(telegram_id=101)
        await self.choose("Отправить заявку")
        restored = await self.services.conversations.get_character_draft(
            telegram_id=101, character_id=11, mode="proposal"
        )
        self.assertIsNotNone(restored)
        self.assert_proposal(restored, original)
        self.assertNotEqual(restored.draft_id, submitted.draft_id)
        self.assertIn("Продолжить изменения", [button.text for button in self.buttons()])
        profile_request = (await self.services.requests.list_my_requests(telegram_id=101))[0]
        change_request = await self.services.dossier_changes.submit_change(
            telegram_id=101,
            character_id=11,
            effects=restored.payload["effects"],
            reason="Награда",
            basis_post_id=restored.payload["basis_post_id"],
            basis_url=restored.payload["basis_url"],
            submission_key=f"telegram:{restored.draft_id}",
            recipient_user_ids=restored.payload["recipient_user_ids"],
        )
        self.assertNotEqual(profile_request.request_id, change_request.request_id)
        self.assertEqual(change_request.payload["effects"][0]["amount_ryo"], 9)

    async def test_status_submission_restores_the_proposal(self):
        original = await self.proposal(102)
        await self.choose("Ранг, клан и статус", 102)
        await self.choose("Статус", 102)
        await self.choose("В архиве", 102)
        await self.choose("Предпросмотр и отправка", 102)
        await self.choose("Отправить заявку", 102)
        saved = await self.services.conversations.get_character_draft(telegram_id=102, character_id=11, mode="proposal")
        self.assert_proposal(saved, original)

    async def test_combat_rank_distinguishes_catalog_selection_and_effect_summary(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.CombatTechnique),
                [
                    {"combat_technique_id": 1, "name": "Огненный шар", "rank": "C", "access_reviewed": True},
                    {"combat_technique_id": 2, "name": "Огненный шар", "rank": "B", "access_reviewed": True},
                ],
            )
        await effect_question(
            self.message,
            self.services,
            101,
            {
                "character_id": 11,
                "mode": "proposal",
                "effects": [],
                "effect": {"kind": "technique", "character_id": 11, "action": "grant", "technique_kind": "combat"},
            },
        )
        self.assertIn("Огненный шар [B]", [button.text for button in self.buttons()])
        await self.choose("Огненный шар [C]")
        state = await self.services.conversations.get(telegram_id=101)
        self.assertEqual(state.payload["effect"]["combat_technique_id"], 1)
        displayed = await named_effect(self.services, 101, state.payload["effect"])
        self.assertEqual(displayed["technique"], "Огненный шар [C]")

    async def test_owned_combat_variants_show_rank_when_removing_or_adding_progress(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.CombatTechnique),
                [
                    {"combat_technique_id": 1, "name": "Огненный шар", "rank": "C", "access_reviewed": True},
                    {"combat_technique_id": 2, "name": "Огненный шар", "rank": "B", "access_reviewed": True},
                ],
            )
            connection.execute(
                sa.insert(db.CharacterCombatTechnique),
                [{"character_id": 11, "combat_technique_id": identifier} for identifier in (1, 2)],
            )
        for action in ("remove", "progress"):
            with self.subTest(action=action):
                await effect_question(
                    self.message,
                    self.services,
                    101,
                    {
                        "character_id": 11,
                        "mode": "proposal",
                        "effects": [],
                        "effect": {
                            "kind": "technique",
                            "character_id": 11,
                            "action": action,
                            "technique_kind": "combat",
                        },
                    },
                )
                labels = [button.text for button in self.buttons()]
                self.assertIn("Огненный шар [C]", labels)
                self.assertIn("Огненный шар [B]", labels)


class MissionTitleRecoveryTests(unittest.IsolatedAsyncioTestCase):
    manager: SqlManager
    services: ApplicationServices
    message: SimpleNamespace
    setUp = mission_fixture.MissionJourneyTests.setUp
    buttons = mission_fixture.MissionJourneyTests.buttons
    choose = mission_fixture.MissionJourneyTests.choose
    enter = mission_fixture.MissionJourneyTests.enter

    async def test_long_title_stays_on_its_input_and_accepts_a_correction(self):
        await forms.handle_form_callback(self.message, self.services, 102, "mnew", [])
        await self.choose("Коноха", 102)
        previous = await self.services.conversations.get(telegram_id=102)
        with self.assertRaises(ApplicationValidationError):
            await self.enter("x" * 257, 102)
        unchanged = await self.services.conversations.get(telegram_id=102)
        self.assertEqual(unchanged.revision, previous.revision)
        self.assertEqual(unchanged.payload["field"], "title")
        await self.enter("Доставка", 102)
        corrected = await self.services.conversations.get(telegram_id=102)
        self.assertEqual(corrected.payload["field"], "description")
        self.assertEqual(corrected.payload["title"], "Доставка")
