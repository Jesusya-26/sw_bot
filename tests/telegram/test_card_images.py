"""Character dossiers retain their portrait throughout rich-card navigation."""

from html.parser import HTMLParser
from io import BytesIO
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock

from PIL import Image

from sw_bot.application.ports.documents import DocumentStorageError
from sw_bot.interfaces.telegram.dossier_view import DOSSIER_CATEGORIES
from sw_bot.interfaces.telegram.handlers.navigation import character_card
from sw_bot.interfaces.telegram.handlers.request_dossier import handle_character_dossier_callback
from sw_bot.interfaces.telegram.handlers.village_views import handle_village_callback
from sw_bot.interfaces.telegram.text import editing_message
from sw_bot.shared.errors.common import AccessDeniedError, EntityNotFoundById


class _VisibleText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        if tag == "br":
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag == "p":
            self.parts.append("\n\n")


def visible_text(rich_message):
    parser = _VisibleText()
    parser.feed(rich_message.html)
    return "".join(parser.parts).strip()


class CardImagesTests(IsolatedAsyncioTestCase):
    def setUp(self):
        buffer = BytesIO()
        Image.new("RGB", (16, 16), "blue").save(buffer, "PNG")
        self.download = SimpleNamespace(
            attachment=SimpleNamespace(attachment_id=1, file_name="фото.png", is_image=True, media_type="image/png"),
            content=buffer.getvalue(),
        )
        self.message = SimpleNamespace(
            chat=SimpleNamespace(id=101),
            message_id=71,
            bot=SimpleNamespace(send_rich_message=AsyncMock()),
            answer=AsyncMock(),
            edit_text=AsyncMock(),
            edit_caption=AsyncMock(),
            edit_media=AsyncMock(),
            edit_reply_markup=AsyncMock(),
            answer_photo=AsyncMock(),
            answer_media_group=AsyncMock(),
            photo=None,
            rich_message=None,
        )
        dossier = SimpleNamespace(
            name="Куби",
            village_id=7,
            status="active",
            sections={"profile": {"name": "Куби", "notes": "Длинная заметка. " * 400}},
        )
        self.services = SimpleNamespace(
            character_queries=SimpleNamespace(
                get_dossier=AsyncMock(return_value=dossier),
                get_current=AsyncMock(return_value=SimpleNamespace(character_id=11)),
            ),
            conversations=SimpleNamespace(get_character_draft=AsyncMock(return_value=None)),
            attachments=SimpleNamespace(
                get_main=AsyncMock(return_value=self.download),
                list_for_target=AsyncMock(
                    return_value=SimpleNamespace(items=[SimpleNamespace(attachment_id=index) for index in range(1, 4)])
                ),
                download=AsyncMock(side_effect=self._download),
            ),
            villages=SimpleNamespace(
                get_entry=AsyncMock(return_value={"name": "Сад", "body": "Описание сада. " * 600, "members": []})
            ),
            identity=SimpleNamespace(
                get_actor=AsyncMock(return_value=SimpleNamespace(is_superadmin=False, admin_village_ids=set())),
                get_presentation_mode=AsyncMock(return_value=False),
            ),
        )

    async def _download(self, *, telegram_id, attachment_id):
        return SimpleNamespace(
            attachment=SimpleNamespace(attachment_id=attachment_id, file_name=f"{attachment_id}.png", is_image=True),
            content=self.download.content,
        )

    def current_character(self, character_id=11):
        self.message.rich_message = SimpleNamespace(
            blocks=[SimpleNamespace(type="anchor", name=f"sw-card-character-{character_id}")]
        )

    def assert_portrait(self, output):
        rich_message = output["rich_message"]
        self.assertIn("<img", rich_message.html)
        self.assertEqual(len(rich_message.media), 1)
        self.message.answer_photo.assert_not_awaited()
        self.message.answer_media_group.assert_not_awaited()
        return rich_message

    async def test_character_opens_one_rich_card_with_portrait_and_full_text_page(self):
        await character_card(self.message, self.services, 101, 11)
        self.message.bot.send_rich_message.assert_awaited_once()
        self.message.answer.assert_not_awaited()
        output = self.message.bot.send_rich_message.call_args.kwargs
        rich_message = self.assert_portrait(output)
        self.assertIn("Куби", visible_text(rich_message))
        self.assertGreater(len(visible_text(rich_message)), 1024)
        destinations = {button.callback_data for row in output["reply_markup"].inline_keyboard for button in row}
        self.assertTrue({"sw:posts:11:1", "sw:files:c:11:all:0", "sw:pass:appearance:11"}.issubset(destinations))

    async def test_presentation_uses_a_native_spoiler_and_keeps_file_actions(self):
        self.services.identity.get_presentation_mode.return_value = True
        await character_card(self.message, self.services, 101, 11)
        output = self.message.bot.send_rich_message.call_args.kwargs
        self.assertIn("Длинная заметка", visible_text(output["rich_message"]))
        self.assertIn("tg-spoiler", output["rich_message"].html)
        destinations = {button.callback_data for row in output["reply_markup"].inline_keyboard for button in row}
        self.assertIn("sw:presentation", destinations)
        self.assertIn("sw:export:11", destinations)
        self.assertIn("sw:files:c:11:all:0", destinations)

    async def test_every_dossier_section_retains_the_portrait_in_the_same_card(self):
        self.current_character()
        for category in DOSSIER_CATEGORIES:
            with self.subTest(category=category):
                self.message.edit_text.reset_mock()
                with editing_message(self.message):
                    await handle_character_dossier_callback(self.message, self.services, 101, "sec", ["11", category])
                self.message.edit_text.assert_awaited_once()
                rich_message = self.assert_portrait(self.message.edit_text.call_args.kwargs)
                self.assertIn(DOSSIER_CATEGORIES[category], visible_text(rich_message))
        self.message.bot.send_rich_message.assert_not_awaited()
        self.message.answer.assert_not_awaited()

    async def test_legacy_photo_button_updates_the_current_rich_overview(self):
        self.current_character()
        with editing_message(self.message):
            await handle_character_dossier_callback(self.message, self.services, 101, "cphoto", ["11", "1", "0"])
        self.message.edit_text.assert_awaited_once()
        self.assert_portrait(self.message.edit_text.call_args.kwargs)
        self.message.edit_caption.assert_not_awaited()
        self.message.edit_media.assert_not_awaited()

    async def test_dossier_pages_keep_the_entire_note_and_portrait(self):
        await character_card(self.message, self.services, 101, 11)
        output = self.message.bot.send_rich_message.call_args.kwargs
        self.current_character()
        bodies = []
        for _ in range(100):
            content = visible_text(self.assert_portrait(output))
            bodies.append(content.split("\n\n", 1)[1])
            buttons = [b for row in output["reply_markup"].inline_keyboard for b in row]
            next_page = next((b for b in buttons if b.text == "Далее"), None)
            if next_page is None:
                break
            _, action, *parts = next_page.callback_data.split(":")
            with editing_message(self.message):
                await handle_character_dossier_callback(self.message, self.services, 101, action, parts)
            output = self.message.edit_text.call_args.kwargs
        self.assertIn("".join(("Длинная заметка. " * 400).split()), "".join("".join(bodies).split()))
        self.message.bot.send_rich_message.assert_awaited_once()
        self.message.answer.assert_not_awaited()

    async def test_changed_portrait_is_used_on_a_legacy_caption_button(self):
        self.current_character()
        self.download.attachment.attachment_id = 2
        replacement = BytesIO()
        Image.new("RGB", (16, 16), "red").save(replacement, "PNG")
        self.download.content = replacement.getvalue()
        with editing_message(self.message):
            await handle_character_dossier_callback(self.message, self.services, 101, "cphoto", ["11", "1", "0"])
        output = self.message.edit_text.call_args.kwargs
        rich_message = self.assert_portrait(output)
        media = rich_message.media[0]["media"]
        with Image.open(BytesIO(media.media.data)) as portrait:
            red, _, blue = portrait.getpixel((0, 0))
        self.assertGreater(red, 200)
        self.assertLess(blue, 50)

    async def test_literal_markup_and_emoji_are_kept_as_text(self):
        notes = "🙂 <не HTML> **буквально** & друзья " * 50
        self.services.character_queries.get_dossier.return_value.sections["profile"]["notes"] = notes
        await character_card(self.message, self.services, 101, 11)
        rich_message = self.assert_portrait(self.message.bot.send_rich_message.call_args.kwargs)
        self.assertIn(notes.rstrip(), visible_text(rich_message))
        self.assertNotIn("<не HTML>", rich_message.html)
        self.assertIn("&lt;не HTML&gt;", rich_message.html)

    async def test_deleted_portrait_on_legacy_button_falls_back_to_text_overview(self):
        self.services.attachments.get_main.return_value = None
        self.message.photo = [SimpleNamespace(file_id="deleted-photo")]
        with editing_message(self.message):
            await handle_character_dossier_callback(self.message, self.services, 101, "cphoto", ["11", "1", "8"])
        self.message.answer.assert_awaited_once()
        self.message.edit_caption.assert_not_awaited()
        self.message.edit_media.assert_not_awaited()

    async def test_invalid_image_keeps_the_text_overview(self):
        self.download.content = b"invalid image"
        await character_card(self.message, self.services, 101, 11)
        self.message.answer.assert_awaited_once()
        self.message.bot.send_rich_message.assert_not_awaited()

    async def test_main_image_access_denial_does_not_fall_back_to_a_card(self):
        self.services.attachments.get_main.side_effect = AccessDeniedError(11, "character")
        with self.assertRaises(AccessDeniedError):
            await character_card(self.message, self.services, 101, 11)
        self.message.answer.assert_not_awaited()
        self.message.bot.send_rich_message.assert_not_awaited()

    async def test_building_pages_retain_all_three_images_without_a_separate_album(self):
        self.message.rich_message = SimpleNamespace(blocks=[SimpleNamespace(type="anchor", name="sw-card-building-1")])
        for parts in (["7", "buildings", "1"], ["7", "buildings", "1", "0"]):
            with editing_message(self.message):
                await handle_village_callback(self.message, self.services, 101, "ventry", parts)
            rich_message = self.message.edit_text.call_args.kwargs["rich_message"]
            self.assertEqual(len(rich_message.media), 3)
        self.message.answer_media_group.assert_not_awaited()
        self.message.answer_photo.assert_not_awaited()
        self.message.answer.assert_not_awaited()

    async def test_storage_failure_does_not_hide_character_text(self):
        self.services.attachments.get_main.side_effect = DocumentStorageError()
        await character_card(self.message, self.services, 101, 11)
        self.message.answer.assert_awaited_once()
        self.message.bot.send_rich_message.assert_not_awaited()

    async def test_concurrent_picture_removal_does_not_hide_character_text(self):
        self.services.attachments.get_main.side_effect = EntityNotFoundById(1, "attachment")
        await character_card(self.message, self.services, 101, 11)
        self.message.answer.assert_awaited_once()
