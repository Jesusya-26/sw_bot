"""Current discovery, global ownership and private mission preview contracts."""

import unittest

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.database import models as db
from sw_bot.modules.attachments.service import AttachmentService
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business import test_missions as fixture
from tests.services.test_attachments import PNG, MemoryDocuments


class MissionDiscoveryTests(unittest.IsolatedAsyncioTestCase):
    manager: fixture.SqlManager
    operations: fixture.OperationFactory
    missions: fixture.MissionService
    workflow: fixture.WorkflowService
    setUp = fixture.MissionTests.setUp

    async def create(self, village_id=7, **fields):
        return await self.missions.create_mission(
            telegram_id=103,
            village_id=village_id,
            title="Разведка",
            description="Задание",
            mission_rank="D",
            max_participants=2,
            **fields,
        )

    async def test_global_mission_can_be_published_and_reviewed_across_villages(self):
        mission = await self.create(None, mission_kind="event")
        self.assertIsNone(mission.data["village_id"])
        self.assertEqual(mission.data["village_name"], "Все деревни")
        with self.assertRaises(ApplicationValidationError):
            await self.missions.publish_mission(telegram_id=103, mission_id=mission.mission_id, audience="village")
        await self.missions.publish_mission(telegram_id=103, mission_id=mission.mission_id, audience="all")
        for actor, character in ((101, 11), (104, 14)):
            visible = await self.missions.list_missions(telegram_id=actor, view="current")
            self.assertEqual([row.mission_id for row in visible], [mission.mission_id])
            request = await self.missions.request_participation(
                telegram_id=actor,
                mission_id=mission.mission_id,
                character_id=character,
            )
            with self.assertRaises(AccessDeniedError):
                await self.workflow.get_review_card(telegram_id=102, request_id=request.request_id)
            await self.workflow.approve_request(telegram_id=103, request_id=request.request_id)
        accepted = await self.missions.get_mission(telegram_id=103, mission_id=mission.mission_id)
        self.assertEqual(len(accepted.participants), 2)
        await self.missions.start_mission(telegram_id=103, mission_id=mission.mission_id)
        report = await self.missions.submit_completion(
            telegram_id=101, mission_id=mission.mission_id, character_id=11, result="success", report="Выполнено"
        )
        preview = await self.workflow.get_review_card(telegram_id=103, request_id=report.request_id)
        snapshot = preview.snapshot
        for participant in snapshot["participants"]:
            participant["result"] = "success"
        await self.workflow.save_review_draft(telegram_id=103, request_id=report.request_id, snapshot=snapshot)
        await self.workflow.approve_request(telegram_id=103, request_id=report.request_id)
        completed = await self.missions.get_mission(telegram_id=104, mission_id=mission.mission_id)
        self.assertEqual(completed.data["status"], "completed")
        self.assertEqual(await self.missions.list_missions(telegram_id=101, view="current"), ())

    async def test_current_hides_final_missions_while_mine_keeps_history(self):
        ids = []
        for status in ("planned", "in_progress", "completed", "failed", "cancelled"):
            mission = await self.create()
            await self.missions.assign_participant(telegram_id=103, mission_id=mission.mission_id, character_id=11)
            ids.append(mission.mission_id)
            with self.manager.engine.begin() as connection:
                connection.execute(
                    sa.update(db.Mission).where(db.Mission.mission_id == mission.mission_id).values(status=status)
                )
        current = await self.missions.list_missions(telegram_id=101, view="current")
        self.assertEqual({item.mission_id for item in current}, set(ids[:2]))
        history = await self.missions.list_missions(telegram_id=101, view="mine")
        self.assertEqual({item.mission_id for item in history}, set(ids))
        self.assertEqual(await self.missions.list_missions(telegram_id=104, view="current"), ())

    async def test_village_admin_cannot_create_a_global_mission(self):
        with self.assertRaises(AccessDeniedError):
            await self.missions.create_mission(
                telegram_id=102, village_id=None, title="Общая", description="", mission_rank="D", max_participants=1
            )

    async def test_preview_obeys_visibility_manager_permissions_and_one_image_limit(self):
        mission = await self.create()
        attachments = AttachmentService(self.operations, MemoryDocuments())
        fields = dict(target_kind="mission", target_id=mission.mission_id, content=PNG, filename="preview.png")
        preview = await attachments.upload(telegram_id=102, submission_key="preview", **fields)
        with self.assertRaises(AccessDeniedError):
            await attachments.download(telegram_id=101, attachment_id=preview.attachment_id)
        await self.missions.publish_mission(telegram_id=103, mission_id=mission.mission_id, audience="village")
        loaded = await attachments.download(telegram_id=101, attachment_id=preview.attachment_id)
        self.assertEqual(loaded.content, PNG)
        with self.assertRaises(AccessDeniedError):
            await attachments.download(telegram_id=104, attachment_id=preview.attachment_id)
        with self.assertRaises(AccessDeniedError):
            await attachments.delete(telegram_id=101, attachment_id=preview.attachment_id)
        with self.assertRaises(ApplicationValidationError):
            await attachments.upload(telegram_id=102, submission_key="second", **fields)
        await attachments.delete(telegram_id=102, attachment_id=preview.attachment_id)
        await attachments.upload(telegram_id=102, submission_key="replacement", **fields)
        fields.update(content=b"document", filename="file.txt")
        with self.assertRaises(ApplicationValidationError):
            await attachments.upload(telegram_id=102, submission_key="not-image", **fields)
