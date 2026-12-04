"""Notification choices preserve review scope and transactional submission."""

import unittest
from datetime import timedelta

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.modules.shinobipass.access import utcnow
from sw_bot.modules.workflow.dossier_changes import DossierChangeService
from sw_bot.modules.workflow.section_edits import SectionEdit
from sw_bot.modules.workflow.service import WorkflowService
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business.registration import seed_approved_registration
from tests.business.storage import SqlManager


class NotificationRecipientTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.operations = OperationFactory(self.manager)
        self.workflow = WorkflowService(self.operations)
        with self.manager.engine.begin() as conn:
            for user_id in range(1, 8):
                conn.execute(
                    sa.insert(db.TelegramUser).values(
                        user_id=user_id,
                        telegram_id=100 + user_id,
                        username=f"user{user_id}",
                        first_name=f"User {user_id}",
                        is_superadmin=user_id == 3,
                        is_questionnaire_reviewer=user_id == 7,
                        is_blocked=user_id == 5,
                    )
                )
            conn.execute(
                sa.insert(db.Village),
                [dict(village_id=7, code="leaf", name="Leaf"), dict(village_id=8, code="mist", name="Mist")],
            )
            for user_id, village_id in ((2, 7), (4, 8), (5, 7), (6, 7)):
                conn.execute(sa.insert(db.VillageAdmin).values(user_id=user_id, village_id=village_id))
            for character_id, user_id, village_id in ((11, 1, 7), (12, 4, 8)):
                conn.execute(
                    sa.insert(db.Character).values(
                        character_id=character_id,
                        user_id=user_id,
                        village_id=village_id,
                        name=f"Character {character_id}",
                        status="active",
                        is_active=True,
                    )
                )

    def recipient_ids(self):
        with self.manager.engine.connect() as conn:
            return (
                conn.execute(
                    sa.select(db.NotificationOutbox.recipient_user_id).where(
                        db.NotificationOutbox.event_type == "request_submitted"
                    )
                )
                .scalars()
                .all()
            )

    async def submit(self, **kwargs):
        return await self.workflow.submit_post(
            telegram_id=101,
            character_id=11,
            url="https://example.org/post",
            post_type="solo",
            submission_key="post",
            **kwargs,
        )

    async def test_selected_subset_and_retry_do_not_broadcast_or_reduce_review_access(self):
        first = await self.submit(recipient_user_ids=[2, 2])
        retry = await self.submit(recipient_user_ids=[3])
        self.assertEqual(first.request_id, retry.request_id)
        self.assertEqual([2], self.recipient_ids())
        self.assertEqual(
            [first.request_id], [r.request_id for r in await self.workflow.list_review_queue(telegram_id=106)]
        )
        with self.assertRaises(AccessDeniedError):
            await self.workflow.get_request(telegram_id=104, request_id=first.request_id)

    async def test_invalid_selection_rolls_back_request_and_outbox(self):
        for selection in ([], [4], [5], [7], [999], [True], ["2"], [2, 4]):
            with self.subTest(selection=selection), self.assertRaises(ApplicationValidationError):
                await self.submit(recipient_user_ids=selection)
            with self.manager.engine.connect() as conn:
                self.assertEqual(0, conn.execute(sa.select(sa.func.count()).select_from(db.Request)).scalar_one())
            self.assertEqual([], self.recipient_ids())

    async def test_default_notifies_only_unblocked_village_admins(self):
        await self.submit()
        self.assertEqual({2, 6}, set(self.recipient_ids()))

    async def test_candidates_authorize_exactly_one_real_context(self):
        rows = await self.workflow.list_notification_recipients(telegram_id=101, character_id=11)
        self.assertEqual({2, 3, 6}, {row["user_id"] for row in rows})
        self.assertEqual("user2", next(row for row in rows if row["user_id"] == 2)["username"])
        with self.assertRaises(AccessDeniedError):
            await self.workflow.list_notification_recipients(telegram_id=101, character_id=12)
        for context in ({}, {"character_id": 11, "mission_id": 1}):
            with self.assertRaises(ApplicationValidationError):
                await self.workflow.list_notification_recipients(telegram_id=101, **context)

    async def test_native_dossier_profile_and_section_submit_to_selected_reviewers(self):
        sections = DossierChangeService(self.operations)
        with self.manager.engine.begin() as conn:
            conn.execute(sa.insert(db.ShinobipassMembership).values(user_id=1, expires_at=utcnow() + timedelta(days=1)))
            conn.execute(
                sa.insert(db.StatType).values(stat_type_id=1, code="power", name="Сила", kind="talent", sort_order=1)
            )
            conn.execute(sa.insert(db.CharacterStat).values(character_id=11, stat_type_id=1, base_value=10))

        self.assertEqual(
            {2, 3, 6},
            {r["user_id"] for r in await sections.notification_recipients(telegram_id=101, character_id=11)},
        )
        with self.assertRaises(AccessDeniedError):
            await sections.notification_recipients(telegram_id=104, character_id=11, administrative=True)
        self.assertEqual(
            {2, 3, 6},
            {
                row["user_id"]
                for row in await sections.notification_recipients(telegram_id=102, character_id=11, administrative=True)
            },
        )

        snapshot = await sections.player_section(telegram_id=101, character_id=11, section="stats")
        edit = SectionEdit(11, "stats", snapshot["revision"], {"stat:1:base": "14"}, [], "", "notify-section")
        _, proof = await sections.preview_player_section(telegram_id=101, edit=edit)
        arguments = {"telegram_id": 101, "edit": edit, "proof": proof}
        with self.assertRaises(ApplicationValidationError):
            await sections.submit_player_section(**arguments, recipient_user_ids=[4])
        with self.manager.engine.connect() as conn:
            self.assertIsNone(conn.scalar(sa.select(db.Request.request_id)))
        original = await sections.submit_player_section(**arguments, recipient_user_ids=[3])
        retry = await sections.submit_player_section(**arguments, recipient_user_ids=[3])
        self.assertEqual(original.request_id, retry.request_id)
        with self.assertRaises(ConflictError):
            await sections.submit_player_section(**arguments, recipient_user_ids=[2])
        self.assertEqual([3], self.recipient_ids())

        await self.workflow.submissions.submit_player_profile(
            telegram_id=102,
            character_id=11,
            profile_version=1,
            changes={"name": "Новое имя"},
            submission_key="notify-profile",
            administrative=True,
            recipient_user_ids=[6],
        )
        self.assertCountEqual([3, 6], self.recipient_ids())

    async def test_transfer_revalidates_current_village(self):
        await self.workflow.list_notification_recipients(telegram_id=101, character_id=11)
        with self.manager.engine.begin() as conn:
            conn.execute(sa.update(db.Character).where(db.Character.character_id == 11).values(village_id=8))
        with self.assertRaises(ApplicationValidationError):
            await self.submit(recipient_user_ids=[2])
        await self.submit(recipient_user_ids=[4])
        self.assertEqual([4], self.recipient_ids())

    async def test_import_candidates_validate_owner_and_submission_is_atomic(self):
        from sw_bot.modules.dossiers.service import DossierImportService
        from tests.business.documents import MemoryDocumentStore

        with self.manager.engine.begin() as conn:
            conn.execute(
                sa.update(db.Character).where(db.Character.character_id == 11).values(status="retired", is_active=False)
            )
            seed_approved_registration(conn, owner_user_id=1, village_id=7, reviewer_user_id=2)
        imports = DossierImportService(self.operations, MemoryDocumentStore())
        draft = await imports.start_import(telegram_id=101)
        with self.assertRaises(ApplicationValidationError):
            await self.workflow.list_notification_recipients(telegram_id=101, draft_id=draft.draft_id)
        await imports.add_source(telegram_id=101, draft_id=draft.draft_id, text="Name: Hero")
        await imports.update_draft(
            telegram_id=101, draft_id=draft.draft_id, snapshot={"profile": {"name": "Hero", "village": "leaf"}}
        )
        rows = await self.workflow.list_notification_recipients(telegram_id=101, draft_id=draft.draft_id)
        self.assertEqual({2, 3, 6}, {r["user_id"] for r in rows})
        with self.assertRaises(AccessDeniedError):
            await self.workflow.list_notification_recipients(telegram_id=104, draft_id=draft.draft_id)
        with self.assertRaises(ApplicationValidationError):
            await imports.submit_import(telegram_id=101, draft_id=draft.draft_id, recipient_user_ids=[4])
        self.assertIsNotNone(await imports.get_draft(telegram_id=101))
        first = await imports.submit_import(telegram_id=101, draft_id=draft.draft_id, recipient_user_ids=[3])
        retry = await imports.submit_import(telegram_id=101, draft_id=draft.draft_id, recipient_user_ids=[2])
        self.assertEqual(first.request_id, retry.request_id)
        self.assertEqual([3], self.recipient_ids())

    async def test_mission_context_and_both_submissions_use_selected_notifications(self):
        from sw_bot.modules.missions.service import MissionService

        missions = MissionService(self.operations)
        mission = await missions.create_mission(
            telegram_id=102, village_id=7, title="Delivery", description="Letter", mission_rank="D", max_participants=2
        )
        with self.assertRaises(AccessDeniedError):
            await self.workflow.list_notification_recipients(telegram_id=104, mission_id=mission.mission_id)
        await missions.publish_mission(telegram_id=102, mission_id=mission.mission_id, audience="village")
        rows = await self.workflow.list_notification_recipients(telegram_id=101, mission_id=mission.mission_id)
        self.assertEqual({2, 3, 6}, {r["user_id"] for r in rows})
        join = await missions.request_participation(
            telegram_id=101, mission_id=mission.mission_id, character_id=11, recipient_user_ids=[3]
        )
        self.assertEqual([3], self.recipient_ids())
        await self.workflow.approve_request(telegram_id=102, request_id=join.request_id)
        await missions.start_mission(telegram_id=102, mission_id=mission.mission_id)
        with self.assertRaises(ApplicationValidationError):
            await missions.submit_completion(
                telegram_id=101,
                mission_id=mission.mission_id,
                character_id=11,
                result="success",
                report="Delivered",
                recipient_user_ids=[4],
            )
        report = await missions.submit_completion(
            telegram_id=101,
            mission_id=mission.mission_id,
            character_id=11,
            result="success",
            report="Delivered",
            recipient_user_ids=[2],
        )
        self.assertEqual([3, 2], self.recipient_ids())
        self.assertNotEqual(join.request_id, report.request_id)

    async def test_profile_status_adjustment_and_dossier_changes_accept_selected_recipients(self):
        from sw_bot.modules.workflow.dossier_changes import DossierChangeService

        await self.workflow.submit_profile_change(
            telegram_id=101, character_id=11, changes={"name": "Hero"}, recipient_user_ids=[3]
        )
        await self.workflow.submit_status_change(
            telegram_id=102, character_id=11, status="active", recipient_user_ids=[2]
        )
        await self.workflow.submit_adjustment(
            telegram_id=102, character_id=11, effects=[], description="Correction", recipient_user_ids=[6]
        )
        with self.manager.engine.begin() as conn:
            conn.execute(sa.insert(db.CharacterWallet).values(character_id=11, balance_ryo=0))
        await DossierChangeService(self.operations).submit_change(
            telegram_id=101,
            character_id=11,
            effects=[{"kind": "wallet", "character_id": 11, "amount_ryo": 1}],
            reason="Reward",
            recipient_user_ids=[3],
        )
        self.assertEqual([3, 2, 6, 3], self.recipient_ids())

    async def test_global_mission_routes_to_players_current_village(self):
        from sw_bot.modules.missions.service import MissionService

        missions = MissionService(self.operations)
        mission = await missions.create_mission(
            telegram_id=103, village_id=7, title="Global", description="Work", mission_rank="D", max_participants=2
        )
        await missions.publish_mission(telegram_id=103, mission_id=mission.mission_id, audience="all")
        candidates = await self.workflow.list_notification_recipients(telegram_id=104, mission_id=mission.mission_id)
        self.assertEqual({3, 4}, {row["user_id"] for row in candidates})
        with self.assertRaises(ApplicationValidationError):
            await missions.request_participation(
                telegram_id=104, mission_id=mission.mission_id, character_id=12, recipient_user_ids=[2]
            )
        join = await missions.request_participation(
            telegram_id=104, mission_id=mission.mission_id, character_id=12, recipient_user_ids=[4]
        )
        self.assertEqual([4], self.recipient_ids())
        await self.workflow.approve_request(telegram_id=103, request_id=join.request_id)
        await missions.start_mission(telegram_id=103, mission_id=mission.mission_id)
        with self.assertRaises(ApplicationValidationError):
            await missions.submit_completion(
                telegram_id=104,
                mission_id=mission.mission_id,
                character_id=12,
                result="success",
                report="Done",
                recipient_user_ids=[2],
            )
        await missions.submit_completion(
            telegram_id=104,
            mission_id=mission.mission_id,
            character_id=12,
            result="success",
            report="Done",
            recipient_user_ids=[4],
        )
        self.assertEqual([4, 4], self.recipient_ids())
