"""Entity navigation retains its media without duplicating chat messages."""

import json
from io import BytesIO
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock

from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.methods import EditMessageText, SendRichMessage
from aiogram.types import BufferedInputFile, InputRichMessage
from PIL import Image

from sw_bot.interfaces.telegram.screens import media_screen, return_callback, view_callback
from sw_bot.interfaces.telegram.style import StyledText, card
from sw_bot.interfaces.telegram.text import editing_message, new_messages, send_text


def portrait(index=1):
    buffer = BytesIO()
    Image.new("RGB", (8, 8), "blue").save(buffer, "JPEG")
    return BufferedInputFile(buffer.getvalue(), filename=f"image-{index}.jpg")


def message(kind=None, target_id=None):
    return SimpleNamespace(
        rich_message=(
            SimpleNamespace(blocks=[SimpleNamespace(type="anchor", name=f"sw-card-{kind}-{target_id}")])
            if kind
            else None
        ),
        photo=None,
        bot=SimpleNamespace(send_rich_message=AsyncMock()),
        chat=SimpleNamespace(id=101),
        message_id=12,
        answer=AsyncMock(),
        edit_text=AsyncMock(),
        edit_reply_markup=AsyncMock(),
    )


class RichScreenTests(IsolatedAsyncioTestCase):
    async def test_photo_and_long_literal_body_are_one_rich_message(self):
        target = message()
        body = "🙂 <script> & **literal**\n" * 90
        with media_screen("character", 4, (portrait(),)):
            await send_text(target, card("Досье", body))
        target.answer.assert_not_awaited()
        payload = target.bot.send_rich_message.await_args.kwargs["rich_message"]
        self.assertIsInstance(payload, InputRichMessage)
        self.assertIn("sw-card-character-4", payload.html)
        self.assertIn("tg://photo?id=image_0", payload.html)
        self.assertEqual(1, len(payload.media))
        self.assertIn("&lt;script&gt; &amp; **literal**", payload.html)
        self.assertEqual(90, payload.html.count("🙂"))

    async def test_sections_of_the_same_character_edit_the_same_message_with_photo(self):
        target = message("character", 4)
        with editing_message(target):
            with media_screen("character", 4, (portrait(),)):
                await send_text(target, card("Статы", "Чакра: 60"))
        target.bot.send_rich_message.assert_not_awaited()
        target.answer.assert_not_awaited()
        target.edit_text.assert_awaited_once()
        payload = target.edit_text.await_args.kwargs["rich_message"]
        self.assertIn("Чакра:", payload.html)
        self.assertEqual(1, len(payload.media))
        self.assertIsNone(target.edit_text.await_args.kwargs["parse_mode"])

    async def test_building_pages_retain_all_three_images_in_one_collage(self):
        target = message("building", 11)
        with editing_message(target):
            with media_screen("building", 11, tuple(portrait(index) for index in range(3))):
                await send_text(target, card("Описание", "Вторая страница"))
        payload = target.edit_text.await_args.kwargs["rich_message"]
        self.assertEqual(3, len(payload.media))
        self.assertEqual(3, payload.html.count("<img "))
        self.assertIn("<tg-collage>", payload.html)
        target.bot.send_rich_message.assert_not_awaited()

    async def test_another_entity_opens_a_new_card_and_retires_old_controls(self):
        target = message("character", 4)
        with editing_message(target):
            with media_screen("building", 11, (portrait(),)):
                await send_text(target, "Новое сооружение")
        target.bot.send_rich_message.assert_awaited_once()
        target.edit_text.assert_not_awaited()
        target.edit_reply_markup.assert_awaited_once_with(reply_markup=None)

    async def test_leaving_the_entity_opens_normal_text_without_pictures(self):
        target = message("character", 4)
        with editing_message(target):
            await send_text(target, "Администрирование")
        target.answer.assert_awaited_once()
        target.edit_text.assert_not_awaited()
        target.edit_reply_markup.assert_awaited_once_with(reply_markup=None)

    async def test_action_receipts_remain_separate_plain_messages(self):
        target = message("character", 4)
        with editing_message(target):
            with media_screen("character", 4, (portrait(),)):
                with new_messages():
                    await send_text(target, "Заявка отправлена")
        target.answer.assert_awaited_once()
        target.bot.send_rich_message.assert_not_awaited()
        target.edit_text.assert_not_awaited()
        target.edit_reply_markup.assert_not_awaited()

    async def test_removed_photos_are_removed_from_existing_entity_card(self):
        target = message("character", 4)
        with editing_message(target):
            with media_screen("character", 4, ()):
                await send_text(target, "Досье без изображения")
        payload = target.edit_text.await_args.kwargs["rich_message"]
        self.assertNotIn("<img ", payload.html)
        target.bot.send_rich_message.assert_not_awaited()

    async def test_failed_entity_edit_is_not_retried_as_a_duplicate_message(self):
        target = message("character", 4)
        target.edit_text.side_effect = TelegramNetworkError(
            method=EditMessageText(chat_id=101, message_id=12, text="x"), message="network failure"
        )
        with self.assertRaises(TelegramNetworkError):
            with editing_message(target):
                with media_screen("character", 4, (portrait(),)):
                    await send_text(target, "Статы")
        target.bot.send_rich_message.assert_not_awaited()
        target.answer.assert_not_awaited()

    async def test_unchanged_entity_screen_is_a_success(self):
        target = message("character", 4)
        target.edit_text.side_effect = TelegramBadRequest(
            method=EditMessageText(chat_id=101, message_id=12, text="x"), message="message is not modified"
        )
        with editing_message(target):
            with media_screen("character", 4, (portrait(),)):
                await send_text(target, "Статы")
        target.bot.send_rich_message.assert_not_awaited()

    async def test_private_image_bytes_are_multipart_files_for_send_and_edit(self):
        target = message()
        with media_screen("building", 11, (portrait(1), portrait(2))):
            await send_text(target, "Личные изображения")
        payload = target.bot.send_rich_message.await_args.kwargs["rich_message"]
        session = AiohttpSession()
        bot = SimpleNamespace(default=DefaultBotProperties())
        try:
            for method in [
                SendRichMessage(chat_id=101, rich_message=payload),
                EditMessageText(chat_id=101, message_id=12, rich_message=payload),
            ]:
                form = session.build_form_data(bot, method)
                fields = {str(field[0]["name"]): field for field in form._fields}
                rich = json.loads(fields["rich_message"][2])
                self.assertEqual(2, len(rich["media"]))
                for media in rich["media"]:
                    reference = media["media"]["media"]
                    self.assertTrue(reference.startswith("attach://"))
                    self.assertIn(reference.removeprefix("attach://"), fields)
                self.assertNotIn("http://", json.dumps(rich))
                self.assertNotIn("https://", json.dumps(rich))
        finally:
            await session.close()

    async def test_source_quotes_are_not_nested_inside_a_paragraph(self):
        target = message()
        content = "Описание\nЦитата <текст>"
        text = StyledText(content, blockquote_spans=[(9, len(content))])
        with media_screen("character", 4, (portrait(),)):
            await send_text(target, text)
        html = target.bot.send_rich_message.await_args.kwargs["rich_message"].html
        before_quote = html.split("<blockquote", 1)[0]
        self.assertIn("<blockquote", html)
        self.assertEqual(before_quote.count("<p>"), before_quote.count("</p>"))
        self.assertIn("&lt;текст&gt;", html)

    async def test_gallery_origin_survives_a_telegram_round_trip(self):
        from html.parser import HTMLParser

        class Anchors(HTMLParser):
            def __init__(self):
                super().__init__()
                self.blocks = []

            def handle_starttag(self, tag, attrs):
                name = dict(attrs).get("name")
                if tag == "a" and name:
                    self.blocks.append({"type": "anchor", "name": name})

        target = message()
        origin = "sw:ventry:1:buildings:11:2"
        view = "sw:files:b:11:all:0"
        with media_screen("building", 11, (portrait(),), view_action=view, return_action=origin):
            await send_text(target, "Галерея")
        html = target.bot.send_rich_message.await_args.kwargs["rich_message"].html
        parser = Anchors()
        parser.feed(html)
        restored = SimpleNamespace(rich_message=SimpleNamespace(blocks=parser.blocks))
        self.assertEqual(origin, return_callback(restored))
        self.assertEqual(view, view_callback(restored))

    def test_corrupt_navigation_anchors_are_ignored(self):
        target = SimpleNamespace(rich_message=SimpleNamespace(blocks=[{"type": "anchor", "name": "sw-return-%%%%%"}]))
        self.assertIsNone(return_callback(target))

    async def test_real_telegram_paragraph_anchors_keep_one_message(self):
        from aiogram.types import RichMessage

        target = message()
        target.rich_message = RichMessage.model_validate(
            {"blocks": [{"type": "paragraph", "text": [{"type": "anchor", "name": "sw-card-character-4"}]}]}
        )
        with editing_message(target):
            with media_screen("character", 4, (portrait(),)):
                await send_text(target, "Инвентарь")
        target.edit_text.assert_awaited_once()
        target.bot.send_rich_message.assert_not_awaited()

    def test_real_telegram_inline_anchors_preserve_gallery_navigation(self):
        from base64 import urlsafe_b64encode

        from aiogram.types import RichMessage

        origin = "sw:ventry:1:buildings:11:2"
        encoded = urlsafe_b64encode(origin.encode()).decode().rstrip("=")
        target = SimpleNamespace(
            rich_message=RichMessage.model_validate(
                {"blocks": [{"type": "paragraph", "text": [{"type": "anchor", "name": "sw-return-" + encoded}]}]}
            )
        )
        self.assertEqual(origin, return_callback(target))
