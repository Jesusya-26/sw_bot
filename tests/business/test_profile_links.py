"""Link edits use the same moderation, versions, and access as other profile changes."""

import unittest

import sqlalchemy as sa
from sqlalchemy.sql.functions import count as sql_count

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.database.models import Character, Request
from tests.business import test_workflow as fixture


class ProfileLinkWorkflowTests(unittest.IsolatedAsyncioTestCase):
    manager: object
    service: object

    def setUp(self):
        fixture.WorkflowTests.setUp(self)
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(Character).where(Character.character_id == 11).values(biography="Архивная биография.")
            )

    async def test_link_changes_are_normalized_and_applied_only_after_review(self):
        request = await self.service.submit_profile_change(
            telegram_id=101,
            character_id=11,
            changes={
                "questionnaire_url": "https://EXAMPLE.org:443/anketa#anchor",
                "origin_post_urls": ["https://T.ME:443/c/123/42#anchor"],
            },
            submission_key="links",
        )
        self.assertEqual(request.payload["questionnaire_url"], "https://example.org/anketa")
        self.assertEqual(request.payload["origin_post_urls"], ["https://t.me/c/123/42"])
        with self.manager.engine.connect() as connection:
            self.assertIsNone(connection.execute(sa.select(Character.questionnaire_url)).scalar_one())
        await self.service.approve_request(telegram_id=102, request_id=request.request_id)
        with self.manager.engine.connect() as connection:
            row = connection.execute(sa.select(Character)).mappings().one()
        self.assertEqual(row["questionnaire_url"], "https://example.org/anketa")
        self.assertEqual(row["origin_post_urls"], ["https://t.me/c/123/42"])
        self.assertEqual(row["biography"], "Архивная биография.")
        self.assertEqual(row["profile_version"], 2)

    async def test_invalid_links_do_not_create_requests(self):
        for changes in [
            {"questionnaire_url": "ftp://example.org/a"},
            {"questionnaire_url": "https://example.org/a\nb"},
            {"origin_post_urls": ["https://example.org/a", False]},
            {"origin_post_urls": ["https://example.org/a", "https://example.org/b"]},
        ]:
            with self.subTest(changes=changes), self.assertRaises(ApplicationValidationError):
                await self.service.submit_profile_change(telegram_id=101, character_id=11, changes=changes)
        with self.manager.engine.connect() as connection:
            self.assertEqual(connection.execute(sa.select(sql_count()).select_from(Request)).scalar_one(), 0)

    async def test_link_changes_keep_profile_version_protection(self):
        request = await self.service.submit_profile_change(
            telegram_id=101, character_id=11, changes={"questionnaire_url": "https://example.org/new"}
        )
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(Character).values(profile_version=2))
        with self.assertRaises(ConflictError):
            await self.service.approve_request(telegram_id=102, request_id=request.request_id)

    async def test_legacy_biography_cannot_be_proposed_as_the_new_questionnaire(self):
        with self.assertRaises(ApplicationValidationError):
            await self.service.submit_profile_change(
                telegram_id=101, character_id=11, changes={"biography": "Новый текст"}
            )
