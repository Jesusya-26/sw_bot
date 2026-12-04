"""Inline navigation preserves media history when switching to a text screen."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramNetworkError
from aiogram.methods import EditMessageReplyMarkup
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from sw_bot.interfaces.telegram import text as delivery
from sw_bot.interfaces.telegram.style import card
from sw_bot.interfaces.telegram.text import editing_message, new_messages, send_text


def message(*, photo=False, content_type=None, can_clear_markup=True):
    target = SimpleNamespace(
        photo=[SimpleNamespace(file_id="portrait")] if photo else None,
        answer=AsyncMock(),
        edit_text=AsyncMock(),
    )
    if content_type is not None:
        target.content_type = content_type
    if can_clear_markup:
        target.edit_reply_markup = AsyncMock()
    return target


def navigation_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Назад", callback_data="sw:char:7")]])


class TextDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_claimed_inline_slot_keeps_followup_text_as_a_new_message(self):
        target = message()
        other = message()

        self.assertFalse(delivery.claim_inline_output(target))
        with editing_message(target):
            self.assertFalse(delivery.claim_inline_output(other))
            with new_messages():
                self.assertFalse(delivery.claim_inline_output(target))
            self.assertTrue(delivery.claim_inline_output(target))
            self.assertFalse(delivery.claim_inline_output(target))
            await send_text(target, "Дополнение к фото")

        target.edit_text.assert_not_awaited()
        self.assertEqual(target.answer.await_args.args[0], "Дополнение к фото")

    async def test_photo_navigation_sends_literal_text_and_removes_old_controls(self):
        target = message(photo=True)
        keyboard = navigation_keyboard()
        text = card("Характер", "Имя: <b>Герой 🐱</b> & друзья", icon="📋")

        with editing_message(target):
            await send_text(target, text, keyboard)

        target.edit_text.assert_not_awaited()
        target.answer.assert_awaited_once()
        delivered = target.answer.await_args
        self.assertEqual(delivered.args[0], text)
        self.assertIsNone(delivered.kwargs["parse_mode"])
        self.assertTrue(delivered.kwargs["entities"])
        self.assertIs(delivered.kwargs["reply_markup"], keyboard)
        target.edit_reply_markup.assert_awaited_once_with(reply_markup=None)

    async def test_other_media_navigation_also_sends_a_text_screen(self):
        target = message(content_type="document")

        with editing_message(target):
            await send_text(target, "Раздел досье")

        target.edit_text.assert_not_awaited()
        target.answer.assert_awaited_once()
        target.edit_reply_markup.assert_awaited_once_with(reply_markup=None)

    async def test_photo_without_markup_edit_support_still_sends_text(self):
        target = message(photo=True, can_clear_markup=False)

        with editing_message(target):
            await send_text(target, "Раздел досье")

        target.edit_text.assert_not_awaited()
        self.assertEqual(target.answer.await_args.args[0], "Раздел досье")

    async def test_text_navigation_still_edits_the_current_screen_once(self):
        target = message(content_type="text")
        keyboard = navigation_keyboard()

        with editing_message(target):
            await send_text(target, "Раздел досье", keyboard)

        target.edit_text.assert_awaited_once()
        edited = target.edit_text.await_args
        self.assertEqual(edited.args[0], "Раздел досье")
        self.assertIsNone(edited.kwargs["parse_mode"])
        self.assertIs(edited.kwargs["reply_markup"], keyboard)
        target.answer.assert_not_awaited()
        target.edit_reply_markup.assert_not_awaited()

    async def test_explicit_new_messages_preserve_photo_controls(self):
        target = message(photo=True)

        with editing_message(target):
            with new_messages():
                await send_text(target, "Экспорт готов")

        target.edit_text.assert_not_awaited()
        target.answer.assert_awaited_once()
        target.edit_reply_markup.assert_not_awaited()

    async def test_multipart_photo_transition_keeps_all_text_and_only_final_controls(self):
        target = message(photo=True)
        keyboard = navigation_keyboard()
        text = card("Раздел досье", "Описание: <>&\n" + "🌙" * 2500, icon="📋")

        with editing_message(target):
            await send_text(target, text, keyboard)

        target.edit_text.assert_not_awaited()
        calls = target.answer.await_args_list
        self.assertGreater(len(calls), 1)
        self.assertEqual("".join(call.args[0] for call in calls), text)
        self.assertTrue(all(call.kwargs["parse_mode"] is None for call in calls))
        self.assertTrue(all(call.kwargs["reply_markup"] is None for call in calls[:-1]))
        self.assertIs(calls[-1].kwargs["reply_markup"], keyboard)
        target.edit_reply_markup.assert_awaited_once_with(reply_markup=None)

    async def test_followup_output_does_not_clear_photo_controls_again(self):
        target = message(photo=True)

        with editing_message(target):
            await send_text(target, "Первый экран")
            await send_text(target, "Дополнительное сообщение")

        target.edit_text.assert_not_awaited()
        self.assertEqual(
            [call.args[0] for call in target.answer.await_args_list], ["Первый экран", "Дополнительное сообщение"]
        )
        target.edit_reply_markup.assert_awaited_once_with(reply_markup=None)

    async def test_unchanged_photo_controls_do_not_fail_the_transition(self):
        target = message(photo=True)
        target.edit_reply_markup.side_effect = TelegramBadRequest(
            method=EditMessageReplyMarkup(chat_id=101, message_id=1), message="message is not modified"
        )

        with editing_message(target):
            await send_text(target, "Раздел досье")

        target.edit_text.assert_not_awaited()
        target.answer.assert_awaited_once()
        target.edit_reply_markup.assert_awaited_once()

    async def test_other_photo_control_errors_propagate_without_retry(self):
        method = EditMessageReplyMarkup(chat_id=101, message_id=1)
        for error in (
            TelegramBadRequest(method=method, message="message can't be edited"),
            TelegramForbiddenError(method=method, message="bot was blocked by the user"),
            TelegramNetworkError(method=method, message="connection reset"),
        ):
            with self.subTest(error=type(error).__name__):
                target = message(photo=True)
                target.edit_reply_markup.side_effect = error

                with self.assertRaises(type(error)):
                    with editing_message(target):
                        await send_text(target, "Раздел досье")

                target.edit_text.assert_not_awaited()
                target.edit_reply_markup.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
