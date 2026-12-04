"""Native player requests preserve ownership, versions and retry semantics."""

import unittest
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError, RequestNotFoundError
from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.modules.workflow.service import WorkflowService
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business.storage import SqlManager


class PlayerRequestTests(unittest.IsolatedAsyncioTestCase):
    """Exercise native request behavior inside the same transactions used by the bot."""

    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.workflow = WorkflowService(OperationFactory(self.manager))
        self.submissions = self.workflow.submissions
        with self.manager.engine.begin() as connection:
            for user_id, superadmin in [(1, False), (2, True), (3, False)]:
                connection.execute(
                    sa.insert(db.TelegramUser).values(
                        user_id=user_id, telegram_id=100 + user_id, is_superadmin=superadmin
                    )
                )
                connection.execute(
                    sa.insert(db.Character).values(
                        character_id=10 + user_id, user_id=user_id, status="active", name=f"Персонаж {user_id}"
                    )
                )
            connection.execute(
                sa.insert(db.ShinobipassMembership).values(
                    user_id=1, expires_at=datetime.now(timezone.utc) + timedelta(hours=1)
                )
            )

    async def test_profile_preview_is_read_only_and_retry_keeps_original_after_version_changes(self):
        arguments = {"telegram_id": 101, "character_id": 11, "profile_version": 1, "changes": {"name": "Новое имя"}}
        result = await self.submissions.preview_player_profile(**arguments)
        self.assertEqual({"name": ("Персонаж 1", "Новое имя")}, result)
        with self.manager.engine.connect() as connection:
            self.assertIsNone(connection.scalar(sa.select(db.Request.request_id)))
        key = uuid4()
        original = await self.submissions.submit_player_profile(**arguments, submission_key=key)
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(db.Character).where(db.Character.character_id == 11).values(profile_version=2))
        retry = await self.submissions.submit_player_profile(**arguments, submission_key=key)
        self.assertEqual(original.request_id, retry.request_id)
        with self.assertRaises(ConflictError):
            await self.submissions.submit_player_profile(**arguments, submission_key=uuid4())
        with self.assertRaises(ConflictError):
            await self.submissions.submit_player_profile(
                **{**arguments, "changes": {"name": "Другое имя"}, "profile_version": 2},
                submission_key=key,
            )

    async def test_subscription_is_checked_under_the_submission_lock(self):
        arguments = {"telegram_id": 101, "character_id": 11, "profile_version": 1, "changes": {"name": "Имя"}}
        await self.submissions.preview_player_profile(**arguments)
        with self.manager.engine.begin() as connection:
            connection.execute(sa.delete(db.ShinobipassMembership).where(db.ShinobipassMembership.user_id == 1))
        with self.assertRaises(ApplicationValidationError):
            await self.submissions.submit_player_profile(**arguments, submission_key=uuid4())
        with self.manager.engine.connect() as connection:
            self.assertIsNone(connection.scalar(sa.select(db.Request.request_id)))

    async def test_review_retains_approved_profile_comparison_after_a_later_edit(self):
        arguments = {"telegram_id": 101, "character_id": 11, "profile_version": 1, "changes": {"name": "Новое имя"}}
        original = await self.submissions.submit_player_profile(**arguments, submission_key=uuid4())
        await self.workflow.approve_request(telegram_id=102, request_id=original.request_id)
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.Character).where(db.Character.character_id == 11).values(name="Позднее имя")
            )

        review = await self.workflow.get_review_card(telegram_id=102, request_id=original.request_id)
        self.assertEqual("Персонаж 1", review.before["name"])
        self.assertEqual("Новое имя", review.after["name"])

    async def test_player_admin_cannot_edit_or_read_another_players_private_data(self):
        with self.assertRaises(AccessDeniedError):
            await self.submissions.preview_player_profile(
                telegram_id=102, character_id=11, profile_version=1, changes={"name": "Чужое имя"}
            )
        with self.assertRaises(ApplicationValidationError):
            await self.submissions.preview_player_profile(
                telegram_id=102, character_id=12, profile_version=1, changes={"status": "archived"}
            )
        submitted = await self.workflow.submit_profile_change(
            telegram_id=101, character_id=11, changes={"name": "Новый профиль"}
        )
        with self.assertRaises(RequestNotFoundError):
            await self.workflow.queries.get_my_request(telegram_id=102, request_id=submitted.request_id)
        own, own_subject = await self.workflow.queries.get_my_request(telegram_id=101, request_id=submitted.request_id)
        self.assertEqual(submitted.request_id, own.request_id)
        self.assertTrue(own_subject)

    async def test_web_post_uses_the_same_workflow_and_protects_replay(self):
        fields = {
            "telegram_id": 101,
            "character_id": 11,
            "url": "https://example.org/player-post#anchor",
            "post_type": "solo",
            "submission_key": uuid4(),
        }
        submitted = await self.submissions.submit_player_post(**fields)
        duplicate = await self.submissions.submit_player_post(**fields)
        self.assertEqual(submitted.request_id, duplicate.request_id)
        with self.assertRaises(ConflictError):
            await self.submissions.submit_player_post(**{**fields, "url": "https://example.org/other"})
        self.assertEqual("https://example.org/player-post", submitted.payload["url"])
