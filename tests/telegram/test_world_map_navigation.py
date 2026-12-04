"""The world atlas launches from Telegram without starting or replacing an input flow."""

import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.types import Chat, Message, User

from sw_bot.application.identity import Actor
from sw_bot.interfaces.telegram.handlers.application import create_router
from sw_bot.interfaces.telegram.handlers.system import create_router as create_system_router
from sw_bot.interfaces.telegram.presentation import main_keyboard


class WorldMapNavigationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.actor = Actor(2, False, False, frozenset())
        self.bot = AsyncMock()
        self.bot.me.return_value = User(id=42, is_bot=True, first_name="Test", username="atlas_test_bot")
        self.services = SimpleNamespace(
            identity=SimpleNamespace(get_actor=AsyncMock(return_value=self.actor)),
            conversations=SimpleNamespace(get=AsyncMock(return_value=None)),
        )

    async def send(self, text, *, chat_type="private"):
        update = Message(
            message_id=10,
            date=datetime(2026, 11, 29, tzinfo=timezone.utc),
            chat=Chat(id=102, type=chat_type),
            from_user=User(id=102, is_bot=False, first_name="Player"),
            text=text,
        ).as_(self.bot)
        router = create_system_router() if text.startswith("/start") else create_router()
        await router.propagate_event("message", update, bot=self.bot, services=self.services)

    def test_main_keyboard_advertises_enabled_atlas(self):
        for value, visible in [("1", True), ("0", False)]:
            with self.subTest(value=value), patch.dict("os.environ", WORLD_MAP_ENABLED=value):
                rows = [[button.text for button in row] for row in main_keyboard(self.actor).keyboard]
                if visible:
                    self.assertEqual(["Карта мира"], rows[1])
                self.assertEqual("Карта мира" in {label for row in rows for label in row}, visible)

    async def test_command_and_menu_send_an_inline_web_app_button(self):
        with patch.dict("os.environ", WORLD_MAP_ENABLED="1", DOSSIER_EDITOR_URL="https://atlas.example/app/dossier"):
            for text in ("/map", "/map@atlas_test_bot", "Карта мира", "/start map"):
                with self.subTest(text=text):
                    self.bot.reset_mock()
                    await self.send(text)
                    self.bot.assert_awaited_once()
                    markup = self.bot.await_args.args[0].reply_markup
                    self.assertEqual(markup.inline_keyboard[0][0].web_app.url, "https://atlas.example/app/map")
        self.services.conversations.get.assert_not_awaited()
        self.services.identity.get_actor.assert_not_awaited()

    async def test_group_commands_and_missing_https_do_not_launch_the_atlas(self):
        with patch.dict("os.environ", WORLD_MAP_ENABLED="1", DOSSIER_EDITOR_URL="http://localhost:58080/app/dossier"):
            await self.send("/map", chat_type="group")
            self.bot.assert_not_awaited()
            await self.send("/map")
        self.assertIsNone(self.bot.await_args.args[0].reply_markup)
