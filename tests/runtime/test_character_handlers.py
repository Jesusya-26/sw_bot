"""Telegram uses trusted senders and keeps character data in private chats."""

import importlib
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from aiogram.filters import CommandObject
from aiogram.types import CallbackQuery

from sw_bot.application.errors import ApplicationValidationError, BlockedActorError, UnknownActorError
from sw_bot.interfaces.telegram.middlewares.exception_handler import ExceptionHandlerMiddleware
from sw_bot.modules.characters.contracts import CharacterSummary


class CharacterHandlerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.handlers = importlib.import_module("sw_bot.interfaces.telegram.handlers.characters")
        self.message = SimpleNamespace(
            from_user=SimpleNamespace(id=101), chat=SimpleNamespace(type="private"), answer=AsyncMock()
        )
        self.character = CharacterSummary(12, "<b>Name & more</b>", 7, 2, None, "active", True)
        self.services = SimpleNamespace(
            characters=SimpleNamespace(
                get_active=AsyncMock(return_value=self.character), select_active=AsyncMock(return_value=self.character)
            )
        )

    async def test_me_uses_sender_and_preserves_database_text_as_literal_text(self):
        await self.handlers.me(self.message, self.services)
        self.services.characters.get_active.assert_awaited_once_with(telegram_id=101)
        answer = self.message.answer.call_args.args[0]
        self.assertIn("<b>Name & more</b>", answer)
        self.assertIn("12", answer)
        self.assertNotIn("&lt;b&gt;", answer)
        self.assertIsNone(self.message.answer.call_args.kwargs["parse_mode"])
        self.assertTrue(self.message.answer.call_args.kwargs["entities"])

    async def test_group_and_anonymous_events_do_not_read_a_profile(self):
        for chat_type, sender in (("group", SimpleNamespace(id=101)), ("private", None)):
            self.message.chat.type = chat_type
            self.message.from_user = sender
            await self.handlers.me(self.message, self.services)
            await self.handlers.select_character(
                self.message, CommandObject(command="character", args="12"), self.services
            )
        self.services.characters.get_active.assert_not_awaited()
        self.services.characters.select_active.assert_not_awaited()

    async def test_select_uses_sender_and_positive_character_id(self):
        await self.handlers.select_character(self.message, CommandObject(command="character", args="12"), self.services)
        self.services.characters.select_active.assert_awaited_once_with(telegram_id=101, character_id=12)
        self.assertIsNone(self.message.answer.call_args.kwargs["parse_mode"])
        self.assertIn(self.character.name, self.message.answer.call_args.args[0])
        self.assertTrue(self.message.answer.call_args.kwargs["entities"])

    async def test_bad_selection_arguments_do_not_reach_business_logic(self):
        for args in (None, "", "-1", "0", "12 101", "abc", "9" * 100):
            with self.subTest(args=args):
                await self.handlers.select_character(
                    self.message, CommandObject(command="character", args=args), self.services
                )
        self.services.characters.select_active.assert_not_awaited()
        self.assertIn("parse_mode", self.message.answer.call_args.kwargs)
        self.assertIsNone(self.message.answer.call_args.kwargs["parse_mode"])

    async def test_no_active_character_has_an_actionable_answer(self):
        self.services.characters.get_active.return_value = None
        await self.handlers.me(self.message, self.services)
        self.assertIn("/character", self.message.answer.call_args.args[0])
        self.assertIn("parse_mode", self.message.answer.call_args.kwargs)
        self.assertIsNone(self.message.answer.call_args.kwargs["parse_mode"])


class BusinessErrorPresentationTests(unittest.IsolatedAsyncioTestCase):
    async def test_expected_failure_is_safe_and_does_not_log_traceback(self):
        logger = Mock(awarning=AsyncMock(), aexception=AsyncMock())
        middleware = ExceptionHandlerMiddleware(logger)
        event = SimpleNamespace(message=SimpleNamespace(answer=AsyncMock()))
        for error, text in ((UnknownActorError(), "зарегистрирован"), (BlockedActorError(), "заблокирован")):
            with self.subTest(error=type(error).__name__):
                data = {}
                await middleware(AsyncMock(side_effect=error), event, data)
                self.assertTrue(data["exception_handled"])
                result = event.message.answer.call_args.kwargs
                self.assertIn(text, event.message.answer.call_args.args[0])
                self.assertIsNone(result["parse_mode"])
                self.assertTrue(any(entity.type == "bold" for entity in result["entities"]))
        logger.aexception.assert_not_awaited()

    async def test_callback_failure_uses_callback_alert(self):
        callback = Mock(spec=CallbackQuery)
        callback.answer = AsyncMock()
        callback.message = SimpleNamespace(answer=AsyncMock())
        logger = Mock(awarning=AsyncMock(), aexception=AsyncMock())
        await ExceptionHandlerMiddleware(logger)(AsyncMock(side_effect=UnknownActorError()), callback, {})
        callback.answer.assert_awaited_once()
        callback.message.answer.assert_not_awaited()
        self.assertTrue(callback.answer.call_args.kwargs["show_alert"])

    async def test_long_callback_error_stays_plain_and_fits_the_alert_limit(self):
        callback = Mock(spec=CallbackQuery)
        callback.answer = AsyncMock()
        callback.message = SimpleNamespace(answer=AsyncMock())
        logger = Mock(awarning=AsyncMock(), aexception=AsyncMock())
        await ExceptionHandlerMiddleware(logger)(
            AsyncMock(side_effect=ApplicationValidationError("<b>Ошибка & 🐱</b> " + "🐱" * 180)), callback, {}
        )
        text = callback.answer.call_args.args[0]
        self.assertIn("<b>Ошибка & 🐱</b>", text)
        self.assertLessEqual(len(text.encode("utf-16-le")) // 2, 200)
        self.assertTrue(text.endswith("…"))
        self.assertNotIn("entities", callback.answer.call_args.kwargs)
        callback.message.answer.assert_not_awaited()

    async def test_message_error_keeps_user_markup_literal(self):
        event = SimpleNamespace(message=SimpleNamespace(answer=AsyncMock()))
        logger = Mock(awarning=AsyncMock(), aexception=AsyncMock())
        await ExceptionHandlerMiddleware(logger)(
            AsyncMock(side_effect=ApplicationValidationError("Исправьте <b>имя & 🐱</b>.")), event, {}
        )
        result = event.message.answer.call_args.kwargs
        self.assertIn("Исправьте <b>имя & 🐱</b>.", event.message.answer.call_args.args[0])
        self.assertIsNone(result["parse_mode"])


if __name__ == "__main__":
    unittest.main()
