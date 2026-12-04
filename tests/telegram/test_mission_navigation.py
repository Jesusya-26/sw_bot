"""Missions sit inside character navigation and reuse one editable preview card."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from sw_bot.bootstrap.services import ApplicationServices
from sw_bot.interfaces.telegram.handlers import attachments
from sw_bot.interfaces.telegram.handlers.form_missions import handle_mission_callback
from sw_bot.interfaces.telegram.handlers.navigation import show_admin
from sw_bot.interfaces.telegram.presentation import main_keyboard
from sw_bot.interfaces.telegram.text import editing_message
from tests.services.test_attachments import PNG
from tests.telegram import test_mission_journey as fixture


class MissionNavigationTests(unittest.IsolatedAsyncioTestCase):
    services: ApplicationServices
    message: SimpleNamespace
    setUp = fixture.MissionJourneyTests.setUp
    buttons = fixture.MissionJourneyTests.buttons

    async def test_main_keyboard_has_help_and_pass_and_admin_prioritizes_requests(self):
        actor = await self.services.identity.get_actor(telegram_id=103)
        labels = [button.text for row in main_keyboard(actor).keyboard for button in row]
        self.assertIn("Помощь", labels)
        self.assertIn("🌟 SHINOBIPASS", labels)
        self.assertNotIn("Миссии", labels)
        self.assertNotIn("Ещё", labels)
        await show_admin(self.message, self.services, 103)
        labels = [button.text for button in self.buttons()]
        self.assertLess(labels.index("Очередь заявок"), labels.index("Миссии"))
        self.assertLess(labels.index("Деревни"), labels.index("Миссии"))

    async def test_player_opens_current_missions_with_separate_history(self):
        for title, status in (("Текущее задание", "planned"), ("Старое задание", "cancelled")):
            mission = await self.services.missions.create_mission(
                telegram_id=102, village_id=7, title=title, description="Условия", mission_rank="D", max_participants=1
            )
            await self.services.missions.assign_participant(
                telegram_id=102, mission_id=mission.mission_id, character_id=11
            )
            if status == "cancelled":
                await self.services.missions.cancel_mission(
                    telegram_id=102, mission_id=mission.mission_id, reason="Отмена"
                )
        await handle_mission_callback(self.message, self.services, 101, "missions", [])
        labels = [button.text for button in self.buttons()]
        self.assertTrue(any("Текущее задание" in label for label in labels))
        self.assertFalse(any("Старое задание" in label for label in labels))
        self.assertIn("Мои миссии", labels)
        await handle_mission_callback(self.message, self.services, 101, "missions", ["mine", "0"])
        self.assertTrue(any("Старое задание" in button.text for button in self.buttons()))

    async def test_preview_and_text_share_a_card_and_gallery_returns_to_mission(self):
        mission = await self.services.missions.create_mission(
            telegram_id=102,
            village_id=7,
            title="Разведка",
            description="Описание",
            mission_rank="D",
            max_participants=1,
        )
        await self.services.attachments.upload(
            telegram_id=102,
            target_kind="mission",
            target_id=mission.mission_id,
            content=PNG,
            filename="preview.png",
            submission_key="preview",
        )
        message = SimpleNamespace(
            answer=AsyncMock(),
            chat=SimpleNamespace(id=102),
            bot=SimpleNamespace(send_rich_message=AsyncMock()),
            edit_text=AsyncMock(),
            edit_reply_markup=AsyncMock(),
            rich_message=None,
        )
        await handle_mission_callback(message, self.services, 102, "mission", [str(mission.mission_id)])
        output = message.bot.send_rich_message.call_args.kwargs["rich_message"]
        self.assertEqual(len(output.media), 1)
        self.assertIn("Описание", output.html)
        message.rich_message = SimpleNamespace(
            blocks=[SimpleNamespace(type="anchor", name=f"sw-card-mission-{mission.mission_id}")]
        )
        with editing_message(message):
            await attachments.handle_attachment_callback(
                message, self.services, 102, "files", ["m", str(mission.mission_id), "image", "0"]
            )
        self.assertEqual(message.bot.send_rich_message.await_count, 1)
        message.edit_text.assert_awaited_once()
        callbacks = [
            button.callback_data
            for row in message.edit_text.call_args.kwargs["reply_markup"].inline_keyboard
            for button in row
        ]
        self.assertIn(f"sw:mission:{mission.mission_id}", callbacks)
