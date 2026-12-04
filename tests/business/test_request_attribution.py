"""Submission metadata exposed by authorized request and moderation views."""

import unittest
from datetime import datetime

import sqlalchemy as sa

from sw_bot.application.operations import OperationFactory
from sw_bot.database.models import Character, Request, TelegramUser, Village, VillageAdmin
from sw_bot.modules.workflow.service import WorkflowService
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business.storage import SqlManager


class RequestAttributionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.service = WorkflowService(OperationFactory(self.manager))
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(TelegramUser),
                [
                    {
                        "user_id": 1,
                        "telegram_id": 101,
                        "username": "player",
                        "first_name": "Player",
                        "last_name": "One",
                    },
                    {"user_id": 2, "telegram_id": 102, "username": "admin", "first_name": "Admin", "last_name": None},
                    {"user_id": 3, "telegram_id": 103, "username": "outsider", "first_name": None, "last_name": None},
                ],
            )
            connection.execute(sa.insert(Village).values(village_id=7, code="konoha", name="Коноха"))
            connection.execute(sa.insert(VillageAdmin).values(user_id=2, village_id=7))
            connection.execute(
                sa.insert(Character).values(
                    character_id=11, user_id=1, name="Персонаж", village_id=7, status="active", is_active=True
                )
            )

    async def _submit_post(self):
        return await self.service.submit_post(
            telegram_id=101,
            character_id=11,
            url="https://example.org/post",
            post_type="solo",
            submission_key="attribution-post",
        )

    async def test_request_and_review_show_submitter_and_exact_submission_time(self):
        request = await self._submit_post()
        submitted_at = datetime(2026, 10, 18, 20, 15, 30)
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(Request).where(Request.request_id == request.request_id).values(submitted_at=submitted_at)
            )

        own_view = await self.service.get_request(telegram_id=101, request_id=request.request_id)
        review = await self.service.get_review_card(telegram_id=102, request_id=request.request_id)

        for view in (own_view, review.request):
            with self.subTest(view=view):
                self.assertEqual("player", getattr(view, "submitter_username", None))
                self.assertEqual("Player One", getattr(view, "submitter_display_name", None))
                self.assertEqual(submitted_at, getattr(view, "created_at", None))

    async def test_current_account_name_remains_available_without_username(self):
        request = await self._submit_post()
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(TelegramUser)
                .where(TelegramUser.user_id == 1)
                .values(username=None, first_name="New", last_name="Name")
            )

        view = await self.service.get_request(telegram_id=102, request_id=request.request_id)

        self.assertIsNone(getattr(view, "submitter_username", None))
        self.assertEqual("New Name", getattr(view, "submitter_display_name", None))

    async def test_attribution_does_not_make_a_request_visible_to_other_players(self):
        request = await self._submit_post()

        with self.assertRaises(AccessDeniedError):
            await self.service.get_request(telegram_id=103, request_id=request.request_id)
        with self.assertRaises(AccessDeniedError):
            await self.service.get_review_card(telegram_id=103, request_id=request.request_id)


if __name__ == "__main__":
    unittest.main()
