"""Free missions are discoverable, capacity is visible, and joining requires review."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from sw_bot.bootstrap.services import create_services
from sw_bot.interfaces.telegram.handlers import forms
from sw_bot.interfaces.telegram.handlers.form_missions import handle_mission_callback
from sw_bot.interfaces.telegram.handlers.form_review import review_card
from tests.business import test_missions as fixture
from tests.business.documents import MemoryDocumentStore


class MissionJourneyTests(unittest.IsolatedAsyncioTestCase):
    manager: fixture.SqlManager

    def setUp(self):
        fixture.MissionTests.setUp(self)
        self.services = create_services(self.manager, documents=MemoryDocumentStore())
        self.message = SimpleNamespace(answer=AsyncMock())

    def buttons(self):
        return [
            button for row in self.message.answer.call_args.kwargs["reply_markup"].inline_keyboard for button in row
        ]

    async def choose(self, label, telegram_id):
        button = next(button for button in self.buttons() if label == button.text)
        _, action, *parts = button.callback_data.split(":")
        await forms.handle_form_callback(self.message, self.services, telegram_id, action, parts)

    async def enter(self, text, telegram_id):
        state = await self.services.conversations.get(telegram_id=telegram_id)
        self.message.text = text
        await forms.handle_form_message(self.message, self.services, telegram_id, state)

    async def test_admin_replaces_and_removes_member_from_card(self):
        mission = await self.services.missions.create_mission(
            telegram_id=102, village_id=7, title="Состав", description="Проверка", mission_rank="D", max_participants=1
        )
        await self.services.missions.assign_participant(telegram_id=102, mission_id=mission.mission_id, character_id=11)
        await handle_mission_callback(self.message, self.services, 102, "mission", [str(mission.mission_id)])
        await self.choose("Управление составом", 102)
        await self.choose("Игрок 1", 102)
        await self.choose("Заменить участника", 102)
        await self.choose("Игрок 6", 102)
        await self.choose("Подтвердить замену", 102)
        current = await self.services.missions.get_mission(telegram_id=102, mission_id=mission.mission_id)
        self.assertEqual([p["character_id"] for p in current.participants], [16])
        await self.choose("Управление составом", 102)
        await self.choose("Игрок 6", 102)
        await self.choose("Снять участника", 102)
        await self.choose("Подтвердить снятие", 102)
        current = await self.services.missions.get_mission(telegram_id=102, mission_id=mission.mission_id)
        self.assertEqual(current.participants, ())
        from sw_bot.shared.errors.common import AccessDeniedError

        with self.assertRaises(AccessDeniedError):
            await handle_mission_callback(self.message, self.services, 101, "mteam", [str(mission.mission_id)])

    async def test_create_wizard_records_the_selected_participant_limit(self):
        await handle_mission_callback(self.message, self.services, 102, "mnew", [])
        await self.choose("Коноха", 102)
        await self.enter("Доставка", 102)
        await self.enter("Доставить письмо", 102)
        await self.choose("Обычная", 102)
        await self.choose("D", 102)
        await self.enter("1", 102)
        await self.choose("Создать миссию", 102)
        missions = await self.services.missions.list_missions(telegram_id=102, view="admin")
        self.assertEqual(len(missions), 1)
        self.assertEqual(missions[0].data["max_participants"], 1)
        self.assertIn("Участники: 0/1", self.message.answer.call_args.args[0])

    async def test_superadmin_creates_global_event_and_gets_preview_controls(self):
        await handle_mission_callback(self.message, self.services, 103, "mnew", [])
        await self.choose("Все деревни", 103)
        await self.enter("Общее событие", 103)
        await self.enter("Условия события", 103)
        await self.choose("Событие", 103)
        await self.choose("A", 103)
        await self.enter("5", 103)
        await self.choose("Создать миссию", 103)
        missions = await self.services.missions.list_missions(telegram_id=103, view="admin")
        self.assertIsNone(missions[0].data["village_id"])
        self.assertEqual(missions[0].data["mission_kind"], "event")
        self.assertIn("Тип: Событие", self.message.answer.call_args.args[0])
        self.assertIn("Превью миссии", [button.text for button in self.buttons()])
        await self.choose("Опубликовать набор", 103)
        self.assertNotIn("Игрокам деревни", [button.text for button in self.buttons()])
        self.assertIn("Всем игрокам", [button.text for button in self.buttons()])

    async def test_free_mission_card_submits_an_application_instead_of_joining_directly(self):
        mission = await self.services.missions.create_mission(
            telegram_id=102, village_id=7, title="Доставка", description="Письмо", mission_rank="D", max_participants=1
        )
        await self.services.missions.publish_mission(telegram_id=102, mission_id=mission.mission_id, audience="village")
        await handle_mission_callback(self.message, self.services, 101, "mission", [str(mission.mission_id)])
        self.assertIn("Участники: 0/1", self.message.answer.call_args.args[0])
        await self.choose("Подать заявку на участие", 101)
        await self.choose("Отправить заявку", 101)
        current = await self.services.missions.get_mission(telegram_id=101, mission_id=mission.mission_id)
        self.assertEqual(current.participants, ())
        requests = await self.services.requests.list_my_requests(telegram_id=101)
        self.assertEqual(requests[0].status, "pending")
        self.assertIn(f"sw:mission:{mission.mission_id}", [button.callback_data for button in self.buttons()])
        await handle_mission_callback(self.message, self.services, 101, "mission", [str(mission.mission_id)])
        self.assertIn("Моя заявка на участие · На рассмотрении", [button.text for button in self.buttons()])
        self.assertNotIn("Подать заявку на участие", [button.text for button in self.buttons()])
        await self.services.moderation.approve_request(telegram_id=102, request_id=requests[0].request_id)
        current = await self.services.missions.get_mission(telegram_id=101, mission_id=mission.mission_id)
        self.assertEqual(len(current.participants), 1)

    async def test_participant_reports_and_admin_reviews_manual_reward(self):
        mission = await self.services.missions.create_mission(
            telegram_id=102, village_id=7, title="Доставка", description="Письмо", mission_rank="D", max_participants=1
        )
        await self.services.missions.assign_participant(telegram_id=102, mission_id=mission.mission_id, character_id=11)
        await self.services.missions.start_mission(telegram_id=102, mission_id=mission.mission_id)
        await handle_mission_callback(self.message, self.services, 101, "mreport", [str(mission.mission_id)])
        await self.choose("Успех", 101)
        await self.enter("Письмо доставлено", 101)
        await self.choose("Без поста", 101)
        await self.choose("Отправить результат", 101)
        request = (await self.services.requests.list_my_requests(telegram_id=101))[0]
        await review_card(self.message, self.services, 102, request.request_id)
        await self.choose("Результаты и награды участников", 102)
        label = next(button.text for button in self.buttons() if button.text.startswith("Игрок 1"))
        await self.choose(label, 102)
        await self.choose("Награда в рё", 102)
        await self.enter("25", 102)
        await review_card(self.message, self.services, 102, request.request_id)
        self.assertIn("Итоговая награда: 25 рё", self.message.answer.call_args.args[0])
        await self.choose("Одобрить показанный результат", 102)
        result = await self.services.missions.get_mission(telegram_id=101, mission_id=mission.mission_id)
        self.assertEqual(result.data["status"], "completed")
        self.assertEqual(result.participants[0]["reward_ryo"], 25)

    async def test_completed_mission_remains_visible_with_an_archived_character(self):
        mission = await self.services.missions.create_mission(
            telegram_id=102, village_id=7, title="Доставка", description="Письмо", mission_rank="D", max_participants=1
        )
        await self.services.missions.assign_participant(telegram_id=102, mission_id=mission.mission_id, character_id=11)
        import sqlalchemy as sa

        from sw_bot.database import models as db

        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.Character).where(db.Character.character_id == 11).values(status="dead", is_active=False)
            )
        visible = await self.services.missions.list_missions(telegram_id=101, view="mine")
        self.assertEqual([item.mission_id for item in visible], [mission.mission_id])
