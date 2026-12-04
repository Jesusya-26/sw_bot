"""Queue totals use the same current scope as pages."""

import unittest

import sqlalchemy as sa

from sw_bot.database.models import Character, TelegramUser
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business import test_workflow


class ReviewQueueCountTests(unittest.IsolatedAsyncioTestCase):
    setUp = test_workflow.WorkflowTests.setUp

    async def test_total_spans_pages_and_allows_own_character_review(self):
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(TelegramUser).where(TelegramUser.user_id == 3).values(is_superadmin=True))
        for index in range(13):
            await self.service.submit_post(
                telegram_id=101, character_id=11, url=f"https://example.org/queue/{index}", post_type="solo"
            )
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(Character).values(
                    character_id=12,
                    user_id=2,
                    name="Администратор",
                    village_id=7,
                    rank_id=1,
                    status="active",
                    is_active=True,
                )
            )
        own = await self.service.submit_post(
            telegram_id=102, character_id=12, url="https://example.org/queue/own", post_type="solo"
        )
        page = await self.service.list_review_queue(telegram_id=102, limit=10)
        self.assertEqual(len(page), 10)
        self.assertEqual(await self.service.count_review_queue(telegram_id=102), 14)
        self.assertEqual(await self.service.count_review_queue(telegram_id=103), 14)
        self.assertEqual(await self.service.count_review_queue(telegram_id=102, village_id=8), 0)
        other = next(row for row in page if row.request_id != own.request_id)
        await self.service.approve_request(telegram_id=102, request_id=other.request_id)
        self.assertEqual(await self.service.count_review_queue(telegram_id=102), 13)
        self.assertEqual(await self.service.count_review_queue(telegram_id=102, status="approved"), 1)
        self.assertEqual(await self.service.count_review_queue(telegram_id=102, request_type="character_profile"), 0)
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(Character).where(Character.character_id == 11).values(village_id=8))
        self.assertEqual(await self.service.count_review_queue(telegram_id=102), 1)
        queue = await self.service.list_review_queue(telegram_id=102)
        self.assertEqual([own.request_id], [row.request_id for row in queue])
        self.assertTrue((await self.service.get_review_card(telegram_id=102, request_id=own.request_id)).can_approve)
        accepted = await self.service.approve_request(telegram_id=102, request_id=own.request_id)
        self.assertEqual("approved", accepted.status)
        self.assertEqual(await self.service.count_review_queue(telegram_id=103), 12)

    async def test_player_cannot_read_admin_totals(self):
        with self.assertRaises(AccessDeniedError):
            await self.service.count_review_queue(telegram_id=101)
