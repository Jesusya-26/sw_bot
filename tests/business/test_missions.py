"""Mission lifecycle uses typed requests, current permissions and immutable rewards."""

import unittest

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.modules.missions.service import MissionService
from sw_bot.modules.workflow.service import WorkflowService
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business.storage import SqlManager


class MissionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.operations = OperationFactory(self.manager)
        self.missions = MissionService(self.operations)
        self.workflow = WorkflowService(self.operations)
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.TelegramUser),
                [dict(user_id=i, telegram_id=100 + i, is_superadmin=i == 3, is_blocked=i == 5) for i in range(1, 7)],
            )
            connection.execute(
                sa.insert(db.Village),
                [dict(village_id=7, code="konoha", name="Коноха"), dict(village_id=8, code="kiri", name="Кири")],
            )
            connection.execute(sa.insert(db.VillageAdmin).values(user_id=2, village_id=7))
            for user_id, village_id in ((1, 7), (2, 7), (4, 8), (5, 7), (6, 7)):
                connection.execute(
                    sa.insert(db.Character).values(
                        character_id=user_id + 10,
                        user_id=user_id,
                        village_id=village_id,
                        name=f"Игрок {user_id}",
                        status="active",
                        is_active=True,
                    )
                )
                connection.execute(sa.insert(db.CharacterWallet).values(character_id=user_id + 10, balance_ryo=0))
                connection.execute(
                    sa.insert(db.CharacterMissionStatistic).values(
                        character_id=user_id + 10, mission_rank="D", success_count=0, failure_count=0
                    )
                )

    async def create(self, **fields):
        return await self.missions.create_mission(
            telegram_id=102,
            village_id=7,
            title="Доставка",
            description="Доставить письмо",
            mission_rank="D",
            max_participants=2,
            **fields,
        )

    async def test_edit_and_delete_enforce_scope_revision_and_preserve_participants(self):
        mission = await self.create()
        target = {"mission_id": mission.mission_id, "revision": mission.data["revision"]}
        fields = {
            "title": "Ночное задание",
            "description": "Проверить маршрут",
            "mission_rank": "C",
            "max_participants": 3,
        }
        with self.assertRaises(AccessDeniedError):
            await self.missions.edit_mission(telegram_id=101, fields=fields, **target)
        with self.assertRaises(AccessDeniedError):
            await self.missions.delete_mission(telegram_id=101, **target)
        await self.missions.edit_mission(telegram_id=102, fields=fields, **target)
        with self.assertRaises(ConflictError):
            await self.missions.delete_mission(telegram_id=102, **target)
        updated = await self.missions.assign_participant(
            telegram_id=102, mission_id=mission.mission_id, character_id=11
        )
        self.assertEqual(fields, {key: updated.data[key] for key in fields})
        target["revision"] = updated.data["revision"]
        await self.missions.delete_mission(telegram_id=102, **target)
        await self.missions.delete_mission(telegram_id=102, **target)
        self.assertEqual((), await self.missions.list_missions(telegram_id=102, view="admin"))
        with self.assertRaises(ApplicationValidationError):
            await self.missions.get_mission(telegram_id=102, mission_id=mission.mission_id)
        with self.manager.engine.connect() as connection:
            self.assertEqual(11, connection.execute(sa.select(db.MissionParticipant.character_id)).scalar_one())

    async def test_delete_requires_resolving_open_requests_and_started_missions(self):
        mission = await self.create()
        published = await self.missions.publish_mission(
            telegram_id=102, mission_id=mission.mission_id, audience="village"
        )
        await self.missions.request_participation(telegram_id=101, mission_id=mission.mission_id, character_id=11)
        with self.assertRaises(ConflictError):
            await self.missions.delete_mission(
                telegram_id=102, mission_id=mission.mission_id, revision=published.data["revision"]
            )
        started = await self.create()
        await self.missions.assign_participant(telegram_id=102, mission_id=started.mission_id, character_id=12)
        current = await self.missions.start_mission(telegram_id=102, mission_id=started.mission_id)
        with self.assertRaises(ConflictError):
            await self.missions.delete_mission(
                telegram_id=102, mission_id=started.mission_id, revision=current.data["revision"]
            )

    async def test_remove_unavailable_member_and_replace_at_capacity(self):
        mission = await self.create()
        for character_id in (11, 12):
            await self.missions.assign_participant(
                telegram_id=102, mission_id=mission.mission_id, character_id=character_id
            )
        current = await self.missions.get_mission(telegram_id=102, mission_id=mission.mission_id)
        replaced = await self.missions.replace_participant(
            telegram_id=102,
            mission_id=mission.mission_id,
            character_id=11,
            replacement_character_id=16,
            expected_revision=current.data["revision"],
        )
        self.assertEqual({p["character_id"] for p in replaced.participants}, {12, 16})
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(db.TelegramUser).where(db.TelegramUser.user_id == 6).values(is_blocked=True))
            connection.execute(
                sa.update(db.Character)
                .where(db.Character.character_id == 16)
                .values(status="archived", is_active=False)
            )
        removed = await self.missions.remove_participant(
            telegram_id=102, mission_id=mission.mission_id, character_id=16, expected_revision=replaced.data["revision"]
        )
        self.assertEqual([p["character_id"] for p in removed.participants], [12])
        await self.missions.start_mission(telegram_id=102, mission_id=mission.mission_id)
        with self.assertRaises(ConflictError):
            await self.missions.remove_participant(telegram_id=102, mission_id=mission.mission_id, character_id=12)

    async def test_failed_replacement_preserves_team_and_rejects_stale_actions(self):
        mission = await self.create()
        assigned = await self.missions.assign_participant(
            telegram_id=102, mission_id=mission.mission_id, character_id=11
        )
        for replacement in (15, 14, 11):
            with self.assertRaises((ApplicationValidationError, AccessDeniedError)):
                await self.missions.replace_participant(
                    telegram_id=102,
                    mission_id=mission.mission_id,
                    character_id=11,
                    replacement_character_id=replacement,
                )
        with self.assertRaises(AccessDeniedError):
            await self.missions.remove_participant(telegram_id=101, mission_id=mission.mission_id, character_id=11)
        with self.assertRaises(ConflictError):
            await self.missions.remove_participant(
                telegram_id=102,
                mission_id=mission.mission_id,
                character_id=11,
                expected_revision=mission.data["revision"],
            )
        current = await self.missions.get_mission(telegram_id=102, mission_id=mission.mission_id)
        self.assertEqual(current.data["revision"], assigned.data["revision"])
        self.assertEqual([p["character_id"] for p in current.participants], [11])

    async def test_create_assign_start_report_and_approve_once(self):
        rank = {"village_id": 7, "mission_rank": "D"}
        with self.assertRaises(AccessDeniedError):
            await self.missions.set_village_statistics(telegram_id=101, **rank, previous=(0, 0), counts=(5, 2))
        await self.missions.set_village_statistics(telegram_id=102, **rank, previous=(0, 0), counts=(5, 2))
        mission = await self.create()
        await self.missions.assign_participant(telegram_id=102, mission_id=mission.mission_id, character_id=11)
        await self.missions.start_mission(telegram_id=102, mission_id=mission.mission_id)
        request = await self.missions.submit_completion(
            telegram_id=101,
            mission_id=mission.mission_id,
            character_id=11,
            result="success",
            report="Письмо доставлено",
            submission_key="report",
        )
        preview = await self.workflow.get_review_card(telegram_id=102, request_id=request.request_id)
        self.assertTrue(preview.can_approve, preview.issues)
        await self.workflow.approve_request(telegram_id=102, request_id=request.request_id)
        await self.workflow.approve_request(telegram_id=102, request_id=request.request_id)
        accepted = await self.missions.get_mission(telegram_id=101, mission_id=mission.mission_id)
        self.assertEqual(accepted.data["status"], "completed")
        with self.assertRaises(ConflictError):
            await self.missions.set_village_statistics(telegram_id=102, **rank, previous=(5, 2), counts=(7, 2))
        with self.manager.engine.connect() as connection:
            self.assertEqual(
                connection.execute(
                    sa.select(db.CharacterMissionStatistic.success_count).where(
                        db.CharacterMissionStatistic.character_id == 11,
                        db.CharacterMissionStatistic.mission_rank == "D",
                    )
                ).scalar_one(),
                1,
            )
            model = db.VillageMissionStatistic
            counts = connection.execute(
                sa.select(model.success_count, model.failure_count).where(
                    model.village_id == 7, model.mission_rank == "D"
                )
            ).one()
            self.assertEqual((6, 2), tuple(counts))

    async def test_creation_notifies_only_selected_villages_without_opening_recruitment(self):
        with self.assertRaises(AccessDeniedError):
            await self.create(notification_village_ids=[8])
        options = {
            "telegram_id": 103,
            "village_id": 7,
            "title": "Проверка",
            "description": "Скрытый план",
            "mission_rank": "C",
            "max_participants": 2,
            "submission_key": "announced-mission",
            "notification_village_ids": [7, 8, 8],
        }
        mission = await self.missions.create_mission(**options)
        retry = await self.missions.create_mission(**options)
        self.assertEqual(mission.mission_id, retry.mission_id)
        self.assertFalse(mission.data["published_at"])
        with self.assertRaises(AccessDeniedError):
            await self.missions.get_mission(telegram_id=104, mission_id=mission.mission_id)
        with self.manager.engine.connect() as connection:
            model = db.NotificationOutbox
            rows = connection.execute(
                sa.select(model.recipient_user_id, model.payload).where(model.event_type == "mission_created")
            ).all()
            self.assertEqual([1, 2, 4, 6], sorted(row.recipient_user_id for row in rows))
            for row in rows:
                self.assertNotIn("mission_id", row.payload)
                self.assertNotIn("Скрытый план", row.payload["text"])

    async def test_publication_joins_are_reviewed_and_capacity_checked(self):
        mission = await self.create()
        await self.missions.publish_mission(telegram_id=102, mission_id=mission.mission_id, audience="village")
        await self.missions.publish_mission(telegram_id=102, mission_id=mission.mission_id, audience="village")
        first = await self.missions.request_participation(
            telegram_id=101, mission_id=mission.mission_id, character_id=11
        )
        self.assertEqual(
            (await self.missions.get_mission(telegram_id=101, mission_id=mission.mission_id)).participants, ()
        )
        await self.workflow.approve_request(telegram_id=102, request_id=first.request_id)
        await self.missions.assign_participant(telegram_id=102, mission_id=mission.mission_id, character_id=16)
        with self.assertRaises(ConflictError):
            await self.missions.assign_participant(telegram_id=102, mission_id=mission.mission_id, character_id=12)
        with self.manager.engine.connect() as connection:
            recipients = (
                connection.execute(
                    sa.select(db.NotificationOutbox.recipient_user_id).where(
                        db.NotificationOutbox.event_type == "mission_published"
                    )
                )
                .scalars()
                .all()
            )
            self.assertEqual(set(recipients), {1, 2, 6})
            self.assertEqual(len(recipients), 3)

    async def test_global_publication_requires_superadmin_and_cross_village_review(self):
        mission = await self.create()
        with self.assertRaises(AccessDeniedError):
            await self.missions.publish_mission(telegram_id=102, mission_id=mission.mission_id, audience="all")
        await self.missions.publish_mission(telegram_id=103, mission_id=mission.mission_id, audience="all")
        request = await self.missions.request_participation(
            telegram_id=104, mission_id=mission.mission_id, character_id=14
        )
        self.assertEqual(await self.workflow.count_review_queue(telegram_id=102), 0)
        with self.assertRaises(AccessDeniedError):
            await self.workflow.approve_request(telegram_id=102, request_id=request.request_id)
        await self.workflow.approve_request(telegram_id=103, request_id=request.request_id)

    async def test_scope_is_rechecked_after_character_transfer(self):
        mission = await self.create()
        await self.missions.publish_mission(telegram_id=102, mission_id=mission.mission_id, audience="village")
        request = await self.missions.request_participation(
            telegram_id=101, mission_id=mission.mission_id, character_id=11
        )
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(db.Character).where(db.Character.character_id == 11).values(village_id=8))
        self.assertEqual(await self.workflow.count_review_queue(telegram_id=102), 0)
        with self.assertRaises(AccessDeniedError):
            await self.workflow.approve_request(telegram_id=102, request_id=request.request_id)

    async def test_cancel_blocks_late_join_and_start(self):
        mission = await self.create()
        await self.missions.publish_mission(telegram_id=102, mission_id=mission.mission_id, audience="village")
        request = await self.missions.request_participation(
            telegram_id=101, mission_id=mission.mission_id, character_id=11
        )
        await self.missions.cancel_mission(telegram_id=102, mission_id=mission.mission_id, reason="Отмена заказчика")
        with self.assertRaises(ConflictError):
            await self.workflow.approve_request(telegram_id=102, request_id=request.request_id)
        with self.assertRaises(ConflictError):
            await self.missions.start_mission(telegram_id=102, mission_id=mission.mission_id)

    async def test_village_admin_can_approve_own_mission_report(self):
        mission = await self.create()
        await self.missions.assign_participant(telegram_id=102, mission_id=mission.mission_id, character_id=12)
        await self.missions.start_mission(telegram_id=102, mission_id=mission.mission_id)
        request = await self.missions.submit_completion(
            telegram_id=102, mission_id=mission.mission_id, character_id=12, result="success", report="Готово"
        )
        queue = await self.workflow.list_review_queue(telegram_id=102)
        self.assertIn(request.request_id, {item.request_id for item in queue})
        result = await self.workflow.approve_request(telegram_id=102, request_id=request.request_id)
        self.assertEqual("approved", result.status)

    async def test_missing_values_are_validated_and_player_cannot_create(self):
        with self.assertRaises(ApplicationValidationError):
            await self.create(mission_kind="unknown")
        with self.assertRaises(AccessDeniedError):
            await self.missions.create_mission(
                telegram_id=101, village_id=7, title="Тест", description="", mission_rank="D", max_participants=1
            )

    async def test_new_character_does_not_reuse_archived_characters_pending_application(self):
        mission = await self.create()
        await self.missions.publish_mission(telegram_id=102, mission_id=mission.mission_id, audience="village")
        old = await self.missions.request_participation(telegram_id=101, mission_id=mission.mission_id, character_id=11)
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.Character)
                .where(db.Character.character_id == 11)
                .values(status="archived", is_active=False)
            )
            connection.execute(
                sa.insert(db.Character).values(
                    character_id=21, user_id=1, village_id=7, name="Новый персонаж", status="active", is_active=True
                )
            )
        new = await self.missions.request_participation(telegram_id=101, mission_id=mission.mission_id, character_id=21)
        self.assertNotEqual(old.request_id, new.request_id)
