"""Global mission lifecycle and preview invariants on disposable PostgreSQL."""

import asyncio
import unittest

import asyncpg
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import create_async_engine

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.application.operations import OperationFactory
from sw_bot.modules.attachments.service import AttachmentService
from sw_bot.modules.missions.service import MissionService
from sw_bot.modules.workflow.service import WorkflowService
from tests.business.documents import MemoryDocumentStore
from tests.db import test_attachments as fixture
from tests.services.test_attachments import PNG


@unittest.skipUnless(fixture.DSN, "requires disposable SW_ATTACHMENTS_TEST_URL")
class MissionPreviewPostgresTests(unittest.IsolatedAsyncioTestCase):
    name: str
    url: URL
    asyncSetUp = fixture.AttachmentPostgresTests.asyncSetUp
    asyncTearDown = fixture.AttachmentPostgresTests.asyncTearDown
    upgrade = fixture.AttachmentPostgresTests.upgrade

    async def test_global_lifecycle_preview_quota_and_immutable_target(self):
        await self.upgrade("head")
        connection = await asyncpg.connect(fixture.DSN, database=self.name)
        try:
            await connection.execute(
                "INSERT INTO auth.telegram_users(telegram_id,is_superadmin) VALUES(111,true),(222,false)"
            )
            character_id = await connection.fetchval(
                """INSERT INTO shinobi.characters(user_id,village_id,name,status)
                SELECT u.user_id,v.village_id,'Участник','active' FROM auth.telegram_users u
                CROSS JOIN villages.villages v WHERE u.telegram_id=222 AND v.code='konoha' RETURNING character_id"""
            )
            await connection.execute("INSERT INTO shinobi.character_wallets(character_id) VALUES($1)", character_id)
        finally:
            await connection.close()
        engine = create_async_engine(self.url)
        operations = OperationFactory(fixture.PostgresManager(engine))
        missions = MissionService(operations)
        attachments = AttachmentService(operations, MemoryDocumentStore())
        workflow = WorkflowService(operations)
        try:
            mission = await missions.create_mission(
                telegram_id=111,
                village_id=None,
                title="Общая",
                description="Описание",
                mission_kind="event",
                mission_rank="D",
                max_participants=2,
            )
            results = await asyncio.gather(
                *(
                    attachments.upload(
                        telegram_id=111,
                        target_kind="mission",
                        target_id=mission.mission_id,
                        content=PNG,
                        filename="preview.png",
                        submission_key=f"preview-{index}",
                    )
                    for index in range(3)
                ),
                return_exceptions=True,
            )
            self.assertEqual(sum(not isinstance(result, Exception) for result in results), 1)
            self.assertEqual(sum(isinstance(result, ApplicationValidationError) for result in results), 2)
            preview = next(result for result in results if not isinstance(result, Exception))
            await missions.publish_mission(telegram_id=111, mission_id=mission.mission_id, audience="all")
            request = await missions.request_participation(
                telegram_id=222, mission_id=mission.mission_id, character_id=character_id
            )
            await workflow.approve_request(telegram_id=111, request_id=request.request_id)
            await missions.start_mission(telegram_id=111, mission_id=mission.mission_id)
            request = await missions.submit_completion(
                telegram_id=222,
                mission_id=mission.mission_id,
                character_id=character_id,
                result="success",
                report="Выполнено",
            )
            await workflow.approve_request(telegram_id=111, request_id=request.request_id)
            completed = await missions.get_mission(telegram_id=222, mission_id=mission.mission_id)
            self.assertEqual(completed.data["status"], "completed")
            self.assertEqual(await missions.list_missions(telegram_id=222, view="current"), ())
            self.assertEqual(
                (await attachments.download(telegram_id=222, attachment_id=preview.attachment_id)).content, PNG
            )
            other = await missions.create_mission(
                telegram_id=111, village_id=None, title="Другая", description="", mission_rank="D", max_participants=1
            )
            connection = await asyncpg.connect(fixture.DSN, database=self.name)
            try:
                with self.assertRaises(asyncpg.RaiseError):
                    await connection.execute(
                        "UPDATE workflow.attachments SET mission_id=$1 WHERE attachment_id=$2",
                        other.mission_id,
                        preview.attachment_id,
                    )
                with self.assertRaises(asyncpg.CheckViolationError):
                    await connection.execute(
                        "UPDATE shinobi.missions SET publication_audience='village' WHERE mission_id=$1",
                        mission.mission_id,
                    )
            finally:
                await connection.close()
        finally:
            await engine.dispose()
