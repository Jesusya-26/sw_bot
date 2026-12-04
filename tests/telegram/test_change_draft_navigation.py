"""Switching Telegram tasks preserves work without accepting input from old screens."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import sqlalchemy as sa

from sw_bot.application.errors import ConflictError
from sw_bot.bootstrap.services import create_services
from sw_bot.database import models as db
from sw_bot.interfaces.telegram.handlers.application import on_callback, on_message
from sw_bot.interfaces.telegram.handlers.form_common import state_set
from tests.business import test_workflow as workflow_fixture
from tests.business.documents import MemoryDocumentStore
from tests.telegram.test_import_flow import Message


class ChangeDraftNavigationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        workflow_fixture.WorkflowTests.setUp(self)
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(db.CharacterWallet).values(character_id=11, balance_ryo=0))
        self.services = create_services(self.manager, documents=MemoryDocumentStore())
        self.message = Message()
        self.message.chat = SimpleNamespace(type="private", id=101)
        self.message.from_user = SimpleNamespace(id=101)

    async def callback(self, data):
        query = SimpleNamespace(message=self.message, from_user=self.message.from_user, data=data, answer=AsyncMock())
        await on_callback(query, self.services)

    async def draft_with_effect(self):
        return await state_set(
            self.services,
            101,
            "adjust_reason",
            {
                "character_id": 11,
                "mode": "proposal",
                "effects": [{"kind": "wallet", "character_id": 11, "amount_ryo": 5}],
            },
        )

    async def test_return_to_dossier_after_opening_post_keeps_accepted_effect(self):
        await self.draft_with_effect()
        await self.callback("sw:postnew:11")
        await self.callback("sw:changes:11")

        state = await self.services.conversations.get(telegram_id=101)
        self.assertEqual([effect["amount_ryo"] for effect in state.payload["effects"]], [5])

    async def test_browsing_dossier_stops_text_from_reaching_previous_input(self):
        previous = await self.draft_with_effect()
        await self.callback("sw:char:11")
        self.message.text = "Сообщение после перехода"
        await on_message(self.message, self.services)

        self.assertIsNone(await self.services.conversations.get(telegram_id=101))
        with self.assertRaises(ConflictError):
            await self.callback(f"sw:reset:{previous.draft_id}:{previous.revision}")

    async def test_explicit_cancel_never_restores_discarded_effect(self):
        await self.draft_with_effect()
        await self.callback("sw:postnew:11")
        await self.callback("sw:changes:11")
        restored = await self.services.conversations.get(telegram_id=101)
        await self.callback(f"sw:reset:{restored.draft_id}:{restored.revision}")
        await self.callback("sw:changes:11")

        state = await self.services.conversations.get(telegram_id=101)
        self.assertEqual(state.payload["effects"], [])
