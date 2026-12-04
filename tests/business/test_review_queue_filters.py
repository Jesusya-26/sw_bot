"""Scoped queue filter reads."""

import unittest
from datetime import datetime, timezone

import sqlalchemy as sa

from sw_bot.database.models import Character, DossierImport, Request, TelegramUser
from sw_bot.modules.workflow.queries import RequestQueries
from tests.business import test_workflow


class ReviewQueueFiltersTests(unittest.IsolatedAsyncioTestCase):
    setUp = test_workflow.WorkflowTests.setUp

    async def test_all_statuses_sort_by_submission_date_without_expanding_access(self):
        requests = []
        for index in range(5):
            requests.append(
                await self.service.submit_post(
                    telegram_id=101, character_id=11, url=f"https://example.org/sorted/{index}", post_type="solo"
                )
            )
        pending, approved, rejected, cancelled, foreign = [request.request_id for request in requests]
        with self.manager.engine.begin() as connection:
            for request_id, status, day in (
                (pending, "pending", 1),
                (approved, "approved", 3),
                (rejected, "rejected", 2),
                (cancelled, "cancelled", 3),
                (foreign, "pending", 4),
            ):
                values = {"status": status, "submitted_at": datetime(2026, 12, day, tzinfo=timezone.utc)}
                if status != "pending":
                    values["decided_at"] = datetime(2026, 12, 4, tzinfo=timezone.utc)
                if status in {"approved", "rejected"}:
                    values["reviewer_user_id"] = 2
                if request_id == foreign:
                    values.update(subject_character_id=None, subject_village_id=8)
                connection.execute(sa.update(Request).where(Request.request_id == request_id).values(**values))

        self.assertEqual(await self.service.count_review_queue(telegram_id=102, status=None), 4)
        newest = await self.service.list_review_queue(telegram_id=102, status=None, sort="newest")
        self.assertEqual([row.request_id for row in newest], [cancelled, approved, rejected, pending])
        oldest = await self.service.list_review_queue(telegram_id=102, status=None, sort="oldest", offset=1, limit=2)
        self.assertEqual([row.request_id for row in oldest], [rejected, approved])
        only_pending = await self.service.list_review_queue(telegram_id=102)
        self.assertEqual([row.request_id for row in only_pending], [pending])

    async def test_approval_sort_uses_decision_date_and_priority_uses_submission_date(self):
        ids = []
        for index in range(2):
            row = await self.service.submit_post(
                telegram_id=101, character_id=11, url=f"https://example.org/decision/{index}", post_type="solo"
            )
            ids.append(row.request_id)
        with self.manager.engine.begin() as connection:
            for index, request_id in enumerate(ids):
                connection.execute(
                    sa.update(Request)
                    .where(Request.request_id == request_id)
                    .values(submitted_at=datetime(2026, 12, 2 - index, tzinfo=timezone.utc))
                )
        priority = await self.service.list_review_queue(telegram_id=102, status="pending", sort="priority")
        self.assertEqual(ids[::-1], [row.request_id for row in priority])
        with self.manager.engine.begin() as connection:
            for index, request_id in enumerate(ids):
                connection.execute(
                    sa.update(Request)
                    .where(Request.request_id == request_id)
                    .values(
                        status="approved",
                        reviewer_user_id=2,
                        decided_at=datetime(2026, 12, 3 + index, tzinfo=timezone.utc),
                    )
                )
        decided = await self.service.list_review_queue(telegram_id=102, status="approved", sort="decided")
        self.assertEqual(ids[::-1], [row.request_id for row in decided])

    async def test_only_dossier_import_links_to_registration(self):
        change = await self.service.submit_profile_change(
            telegram_id=101, character_id=11, changes={"name": "Куби Номи"}, submission_key="with-registration"
        )
        await self.service.approve_request(telegram_id=102, request_id=change.request_id)
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(TelegramUser).where(TelegramUser.user_id == 3).values(is_superadmin=True))
            registration = connection.execute(
                sa.insert(Request)
                .values(
                    request_type="character_registration",
                    status="approved",
                    submitter_user_id=1,
                    reviewer_user_id=3,
                    decided_at=datetime(2026, 12, 4, tzinfo=timezone.utc),
                )
                .returning(Request.request_id)
            ).scalar_one()
            connection.execute(
                sa.update(Character).where(Character.character_id == 11).values(registration_request_id=registration)
            )
        for telegram_id in (101, 103):
            ordinary = await self.service.get_request(telegram_id=telegram_id, request_id=change.request_id)
            self.assertIsNone(ordinary.registration_request_id)
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(DossierImport).values(
                    request_id=change.request_id, registration_request_id=registration, snapshot={}
                )
            )
        for telegram_id, expected in ((101, registration), (103, registration), (102, None)):
            imported = await self.service.get_request(telegram_id=telegram_id, request_id=change.request_id)
            self.assertEqual(imported.registration_request_id, expected)

    async def test_submitter_filter_does_not_expand_current_village(self):
        queries = RequestQueries(self.operations)
        await self.service.submit_post(
            telegram_id=101, character_id=11, url="https://example.org/filter", post_type="solo"
        )
        rows = await queries.list_review_queue(telegram_id=102, submitter_user_id=1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(await queries.count_review_queue(telegram_id=102, submitter_user_id=3), 0)
        self.assertEqual(await queries.list_review_queue(telegram_id=102, submitter_user_id=1, village_id=8), [])

    async def test_options_are_only_submitters_and_current_villages_in_visible_requests(self):
        queries = RequestQueries(self.operations)
        await self.service.submit_post(
            telegram_id=101, character_id=11, url="https://example.org/options", post_type="solo"
        )
        self.assertEqual(
            await queries.list_review_filter_options(telegram_id=102, kind="village"), [{"id": 7, "label": "Коноха"}]
        )
        authors = await queries.list_review_filter_options(telegram_id=102, kind="submitter")
        self.assertEqual([row["id"] for row in authors], [1])
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(Character).where(Character.character_id == 11).values(village_id=8))
        self.assertEqual(await queries.list_review_filter_options(telegram_id=102, kind="submitter"), [])
        self.assertEqual(await queries.list_review_filter_options(telegram_id=102, kind="village"), [])

    async def test_submitter_option_pages_include_own_village_submissions_and_exclude_foreign(self):
        queries = RequestQueries(self.operations)
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(TelegramUser),
                [
                    {"user_id": index, "telegram_id": 1000 + index, "username": f"player{index}"}
                    for index in range(10, 22)
                ],
            )
            connection.execute(
                sa.insert(Request),
                [
                    {
                        "request_type": "manual_adjustment",
                        "submitter_user_id": index,
                        "subject_village_id": 7 if index < 21 else 8,
                        "submitter_comment": "change",
                    }
                    for index in range(10, 22)
                ]
                + [
                    {
                        "request_type": "manual_adjustment",
                        "submitter_user_id": 2,
                        "subject_village_id": 7,
                        "submitter_comment": "own",
                    }
                ],
            )
        first = await queries.list_review_filter_options(telegram_id=102, kind="submitter", limit=10)
        second = await queries.list_review_filter_options(telegram_id=102, kind="submitter", limit=10, offset=10)
        self.assertEqual([row["id"] for row in first], [2, *range(10, 19)])
        self.assertEqual(second, [{"id": 19, "label": "@player19"}, {"id": 20, "label": "@player20"}])
        self.assertEqual(await queries.count_review_queue(telegram_id=102, submitter_user_id=2), 1)
        self.assertEqual(await queries.count_review_queue(telegram_id=102, submitter_user_id=21), 0)
        self.assertEqual(await queries.count_review_queue(telegram_id=102, village_id=8), 0)
