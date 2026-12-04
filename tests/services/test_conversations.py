"""Telegram forms retain their step and reject stale updates."""

import importlib

from sqlalchemy import text

from tests.services.test_read_access import ReadAccessFixture


class ConversationTests(ReadAccessFixture):
    def setUp(self):
        super().setUp()
        with self.engine.begin() as connection:
            connection.execute(
                text(
                    "CREATE TABLE workflow_drafts(draft_id INTEGER PRIMARY KEY AUTOINCREMENT,owner_user_id INTEGER,draft_kind TEXT,request_id INTEGER,revision INTEGER DEFAULT 1,step TEXT,payload JSON,is_closed BOOLEAN DEFAULT 0,created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
                )
            )
        module = importlib.import_module("sw_bot.modules.conversations.service")
        self.service = module.ConversationService(self.operations)

    async def test_form_resumes_and_is_private_to_its_owner(self):
        first = await self.service.set(telegram_id=101, step="post_url", payload={"character_id": 11})
        recovered = await self.service.get(telegram_id=101)
        self.assertEqual(first, recovered)
        self.assertIsNone(await self.service.get(telegram_id=104))
        self.assertEqual("post_url", recovered.step)

    async def test_stale_reply_cannot_overwrite_newer_step(self):
        first = await self.service.set(telegram_id=101, step="first", payload={})
        await self.service.set(telegram_id=101, step="second", payload={}, expected_revision=first.revision)
        with self.assertRaises(ValueError):
            await self.service.set(telegram_id=101, step="stale", payload={}, expected_revision=first.revision)
        self.assertEqual("second", (await self.service.get(telegram_id=101)).step)
        await self.service.clear(telegram_id=101)
        self.assertIsNone(await self.service.get(telegram_id=101))
