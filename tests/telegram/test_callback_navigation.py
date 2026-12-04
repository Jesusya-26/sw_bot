"""Exercise inline navigation through the public callback entry point."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import EditMessageText
from aiogram.types import Chat, InaccessibleMessage, KeyboardButton, Message, ReplyKeyboardMarkup

from sw_bot.interfaces.telegram.handlers.application import on_callback
from sw_bot.interfaces.telegram.middlewares.exception_handler import _notify_about_error
from sw_bot.interfaces.telegram.text import editing_message, send_text
from sw_bot.modules.dossiers.contracts import DossierSnapshot
from sw_bot.modules.workflow.contracts import DecisionPreview, RequestDTO


def callback_fixture(data="sw:rchecks:7:0"):
    snapshot = DossierSnapshot.from_dict(
        {"profile": {"name": "Персонаж"}, "inventory": [{"key": "kunai", "name": "Кунай", "quantity": "1"}]}
    ).to_dict()
    preview = DecisionPreview(
        RequestDTO(7, "character_profile", "pending", 1, None, 2),
        0,
        snapshot,
        (),
        {},
        {},
        snapshot,
        tuple(f"inventory.0.name: Укажите название: Запись {index}." for index in range(8)),
    )
    message = SimpleNamespace(chat=SimpleNamespace(type="private", id=101), answer=AsyncMock(), edit_text=AsyncMock())
    query = SimpleNamespace(message=message, from_user=SimpleNamespace(id=101), data=data, answer=AsyncMock())
    services = SimpleNamespace(
        identity=SimpleNamespace(get_actor=AsyncMock()),
        moderation=SimpleNamespace(get_review_card=AsyncMock(return_value=preview)),
        conversations=SimpleNamespace(get=AsyncMock(return_value=None), clear=AsyncMock()),
    )
    return query, services


class CallbackNavigationTests(unittest.IsolatedAsyncioTestCase):
    async def test_long_callback_error_keeps_recovery_instructions_in_the_chat(self):
        """Deliver the complete instructions when they exceed Telegram's alert limit."""
        body = "Черновик был изменён. " * 13 + "Вернитесь в список и откройте последнюю версию."
        query = SimpleNamespace(
            from_user=SimpleNamespace(id=101),
            message=Message(message_id=7, date=1, chat=Chat(id=101, type="private")),
            answer=AsyncMock(),
        )
        with patch.object(Message, "answer", new_callable=AsyncMock) as answer:
            await _notify_about_error(SimpleNamespace(callback_query=query), body)
        self.assertIn(body, "\n".join(call.args[0] for call in answer.await_args_list))
        self.assertLessEqual(len(query.answer.call_args.args[0]), 200)

    async def test_regular_response_with_an_editable_message_is_still_sent_normally(self):
        query, _ = callback_fixture()

        await send_text(query.message, "Ответ на сообщение пользователя")

        query.message.answer.assert_awaited_once()
        query.message.edit_text.assert_not_awaited()

    async def test_followup_response_does_not_replace_the_first_callback_screen(self):
        query, _ = callback_fixture()

        with editing_message(query.message):
            await send_text(query.message, "Первый экран")
            await send_text(query.message, "Дополнительное сообщение")

        query.message.edit_text.assert_awaited_once()
        self.assertEqual(query.message.edit_text.call_args.args[0], "Первый экран")
        query.message.answer.assert_awaited_once()
        self.assertEqual(query.message.answer.call_args.args[0], "Дополнительное сообщение")

    async def test_reply_keyboard_is_sent_as_a_new_message(self):
        query, _ = callback_fixture()
        keyboard = ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text="Мой персонаж")]])

        with editing_message(query.message):
            await send_text(query.message, "Меню", keyboard)

        query.message.edit_text.assert_not_awaited()
        query.message.answer.assert_awaited_once()
        self.assertIs(query.message.answer.call_args.kwargs["reply_markup"], keyboard)

    async def test_review_checks_button_reaches_authorized_review_and_updates_the_message(self):
        query, services = callback_fixture()

        await on_callback(query, services)

        services.moderation.get_review_card.assert_awaited_once_with(telegram_id=101, request_id=7)
        query.message.edit_text.assert_awaited_once()
        query.message.answer.assert_not_awaited()
        text = query.message.edit_text.call_args.args[0]
        self.assertIn("групп: 8", text)
        self.assertNotIn("inventory.0", text)
        callbacks = [
            button.callback_data
            for row in query.message.edit_text.call_args.kwargs["reply_markup"].inline_keyboard
            for button in row
        ]
        self.assertIn("sw:rchecks:7:1", callbacks)
        query.answer.assert_awaited_once_with()

    async def test_next_check_page_replaces_the_same_message(self):
        query, services = callback_fixture("sw:rchecks:7:1")

        await on_callback(query, services)

        query.message.edit_text.assert_awaited_once()
        query.message.answer.assert_not_awaited()
        callbacks = [
            button.callback_data
            for row in query.message.edit_text.call_args.kwargs["reply_markup"].inline_keyboard
            for button in row
        ]
        self.assertTrue(any(value.startswith("sw:rbgroup:7:0:6:") for value in callbacks))
        self.assertFalse(any(value.startswith("sw:rbgroup:7:0:0:") for value in callbacks))

    async def test_unchanged_message_is_successful_navigation(self):
        query, services = callback_fixture()
        query.message.edit_text.side_effect = TelegramBadRequest(
            method=EditMessageText(text="test", chat_id=101, message_id=1), message="message is not modified"
        )

        await on_callback(query, services)

        query.message.edit_text.assert_awaited_once()
        query.message.answer.assert_not_awaited()
        query.answer.assert_awaited_once_with()

    async def test_other_edit_errors_propagate_and_do_not_leak_callback_context(self):
        query, services = callback_fixture()
        query.message.edit_text.side_effect = TelegramBadRequest(
            method=EditMessageText(text="test", chat_id=101, message_id=1), message="message can't be edited"
        )

        with self.assertRaises(TelegramBadRequest):
            await on_callback(query, services)

        await send_text(query.message, "Обычное сообщение")
        query.message.answer.assert_awaited_once()
        self.assertEqual(query.message.edit_text.await_count, 1)

    async def test_inaccessible_message_has_a_clear_alert(self):
        query, services = callback_fixture()
        query.message = InaccessibleMessage(chat=Chat(id=101, type="private"), message_id=1, date=0)

        await on_callback(query, services)

        query.answer.assert_awaited_once()
        self.assertTrue(query.answer.call_args.kwargs["show_alert"])
        self.assertIn("заново", query.answer.call_args.args[0])
        services.identity.get_actor.assert_not_awaited()

    async def test_long_unpaginated_result_preserves_every_chunk(self):
        query, services = callback_fixture("sw:req:7")
        services.requests = SimpleNamespace(
            get_request=AsyncMock(
                return_value=RequestDTO(
                    7,
                    "post",
                    "approved",
                    1,
                    3,
                    2,
                    description="x" * 8000,
                )
            )
        )

        await on_callback(query, services)

        query.message.edit_text.assert_not_awaited()
        self.assertGreater(query.message.answer.await_count, 1)
        self.assertEqual("".join(call.args[0] for call in query.message.answer.call_args_list).count("x"), 8000)


if __name__ == "__main__":
    unittest.main()
