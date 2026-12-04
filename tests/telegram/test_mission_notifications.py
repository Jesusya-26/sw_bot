"""Mission notifications use the mission card instead of unrelated request navigation."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from sw_bot.interfaces.telegram.notifications import make_sender


class MissionNotificationTests(unittest.IsolatedAsyncioTestCase):
    async def test_creation_notice_does_not_offer_access_to_unpublished_mission(self):
        bot = SimpleNamespace(send_message=AsyncMock())
        await make_sender(bot)(
            SimpleNamespace(
                telegram_id=101,
                request_id=None,
                event_type="mission_created",
                payload={"text": "«Дежурство» [D]."},
            )
        )
        self.assertIn("Создана миссия", bot.send_message.call_args.kwargs["text"])
        self.assertIsNone(bot.send_message.call_args.kwargs["reply_markup"])

    async def test_published_mission_has_one_open_mission_button(self):
        bot = SimpleNamespace(send_message=AsyncMock())
        await make_sender(bot)(
            SimpleNamespace(
                telegram_id=101,
                request_id=None,
                event_type="mission_published",
                payload={"text": "Набор <>&", "mission_id": 7},
            )
        )
        call = bot.send_message.call_args
        self.assertIn("Новая свободная миссия", call.kwargs["text"])
        self.assertIn("Набор <>&", call.kwargs["text"])
        button = call.kwargs["reply_markup"].inline_keyboard[0][0]
        self.assertEqual(button.callback_data, "sw:mission:7")
        self.assertEqual(button.text, "Открыть миссию")
