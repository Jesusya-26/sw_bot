"""Opening a building gallery shows every image independently of file pagination."""

from io import BytesIO
from re import findall
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock

from PIL import Image

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.interfaces.telegram.handlers.application import _cancel_input
from sw_bot.interfaces.telegram.handlers.attachments import (
    choose_attachment,
    handle_attachment_callback,
    show_gallery,
)
from sw_bot.interfaces.telegram.handlers.village_management import _input, choose_village_management
from sw_bot.interfaces.telegram.handlers.village_views import handle_village_callback
from sw_bot.interfaces.telegram.text import editing_message


class BuildingGalleryImagesTests(IsolatedAsyncioTestCase):
    def setUp(self):
        content = BytesIO()
        Image.new("RGB", (16, 16), "blue").save(content, "PNG")
        self.images = tuple(self.attachment(index, image=True) for index in (1, 2, 3))
        self.document = self.attachment(4, image=False)
        self.downloads = {
            image.attachment_id: SimpleNamespace(attachment=image, content=content.getvalue()) for image in self.images
        }

        async def list_files(**options):
            image_filter = options.get("kind") == "image"
            return SimpleNamespace(
                items=self.images if image_filter else (self.document,),
                target_name="Архивная больница",
                village_id=7,
                can_manage=True,
                has_more=not image_filter and options.get("cursor", 0) == 0,
                next_cursor=8,
            )

        async def download(**options):
            return self.downloads[options["attachment_id"]]

        self.state = SimpleNamespace(
            step="village_manage",
            payload={"village_id": 7, "section": "buildings", "entry_id": 44, "changes": {}},
        )
        self.services = SimpleNamespace(
            attachments=SimpleNamespace(
                list_for_target=AsyncMock(side_effect=list_files),
                download=AsyncMock(side_effect=download),
                get=AsyncMock(return_value=self.document),
                delete=AsyncMock(),
            ),
            conversations=SimpleNamespace(
                get=AsyncMock(return_value=self.state),
                clear=AsyncMock(),
                set=AsyncMock(return_value=SimpleNamespace(draft_id=9, revision=1, payload={})),
            ),
            villages=SimpleNamespace(
                get_entry=AsyncMock(return_value={"name": "Больница", "body": "Описание", "members": []})
            ),
            identity=SimpleNamespace(
                get_actor=AsyncMock(
                    return_value=SimpleNamespace(is_blocked=False, is_superadmin=False, admin_village_ids={7})
                )
            ),
        )
        self.message = SimpleNamespace(
            answer=AsyncMock(),
            edit_text=AsyncMock(),
            answer_photo=AsyncMock(),
            answer_media_group=AsyncMock(),
            photo=None,
            rich_message=None,
            bot=SimpleNamespace(send_rich_message=AsyncMock()),
            chat=SimpleNamespace(id=102),
            message_id=99,
            edit_reply_markup=AsyncMock(),
        )

    @staticmethod
    def attachment(identifier, *, image):
        return SimpleNamespace(
            attachment_id=identifier,
            target_kind="building",
            target_id=44,
            file_name=f"image-{identifier}.png" if image else "notes.txt",
            media_type="image/png" if image else "text/plain",
            byte_size=100,
            is_image=image,
            is_main=False,
            can_manage=True,
        )

    def callbacks(self, output=None):
        output = output or self.message.bot.send_rich_message
        return {
            button.callback_data for row in output.call_args.kwargs["reply_markup"].inline_keyboard for button in row
        }

    def assert_all_images(self):
        self.message.answer_media_group.assert_not_awaited()
        self.message.answer_photo.assert_not_awaited()
        output = self.message.edit_text if self.message.edit_text.await_count else self.message.bot.send_rich_message
        media = output.call_args.kwargs["rich_message"].media
        self.assertEqual(
            ["attachment-1.jpg", "attachment-2.jpg", "attachment-3.jpg"],
            [image["media"].media.filename for image in media],
        )

    def current_building_card(self):
        self.message.rich_message = SimpleNamespace(blocks=[SimpleNamespace(type="anchor", name="sw-card-building-44")])

    def adopt_output(self):
        """Reconstruct the anchor blocks Telegram returns after a rich edit."""
        output = self.message.edit_text if self.message.edit_text.await_count else self.message.bot.send_rich_message
        content = output.call_args.kwargs["rich_message"].html
        self.message.rich_message = SimpleNamespace(
            blocks=[SimpleNamespace(type="anchor", name=name) for name in findall(r'<a name="([^"]+)">', content)]
        )

    async def test_open_gallery_embeds_all_three_images_outside_general_file_page(self):
        with editing_message(self.message):
            handled = await handle_attachment_callback(self.message, self.services, 102, "gallery", ["b", "44"])
        self.assertTrue(handled)
        self.assert_all_images()
        self.assertIn("sw:file:4", self.callbacks())
        self.assertIn("sw:vmedit:7:buildings:44", self.callbacks())
        self.message.edit_text.assert_not_awaited()

    async def test_file_pages_and_filters_edit_the_same_building_card_with_images(self):
        await handle_attachment_callback(self.message, self.services, 102, "gallery", ["b", "44"])
        self.current_building_card()
        for kind, cursor in (("all", "8"), ("image", "0")):
            with self.subTest(kind=kind), editing_message(self.message):
                await handle_attachment_callback(self.message, self.services, 102, "files", ["b", "44", kind, cursor])
        self.assert_all_images()
        self.message.bot.send_rich_message.assert_awaited_once()
        self.assertEqual(2, self.message.edit_text.await_count)

    async def test_building_entry_contains_images_and_opens_image_gallery(self):
        await handle_village_callback(self.message, self.services, 102, "ventry", ["7", "buildings", "44"])
        self.assert_all_images()
        self.assertIn("sw:gallery:b:44", self.callbacks())

    async def test_building_description_pages_keep_all_images_in_the_same_message(self):
        self.current_building_card()
        self.services.villages.get_entry.return_value["body"] = "Описание больницы. " * 400
        for index in (0, 1):
            with editing_message(self.message):
                await handle_village_callback(
                    self.message, self.services, 102, "vbdetail", ["7", "44", "description", str(index)]
                )
        self.assert_all_images()
        self.assertEqual(2, self.message.edit_text.await_count)
        self.message.bot.send_rich_message.assert_not_awaited()

    async def test_building_field_input_keeps_images(self):
        self.current_building_card()
        self.state.revision = 1
        with editing_message(self.message):
            await _input(self.message, self.services, 102, self.state.payload, "name", "Новое название", self.state)
        self.assert_all_images()
        self.message.edit_text.assert_awaited_once()

    async def test_gallery_image_has_one_preview_and_neighbor_buttons(self):
        self.current_building_card()
        self.services.attachments.get.return_value = self.images[1]
        with editing_message(self.message):
            await handle_attachment_callback(self.message, self.services, 102, "file", ["2"])
        self.message.answer_media_group.assert_not_awaited()
        self.message.answer_photo.assert_not_awaited()
        self.message.bot.send_rich_message.assert_not_awaited()
        output = self.message.edit_text.call_args.kwargs
        self.assertIn("Изображение 2 из 3", output["rich_message"].html)
        media = output["rich_message"].media
        self.assertEqual(["attachment-2.jpg"], [item["media"].media.filename for item in media])
        callbacks = self.callbacks(self.message.edit_text)
        self.assertIn("sw:file:1", callbacks)
        self.assertIn("sw:file:3", callbacks)
        self.assertIn("sw:gallery:b:44", callbacks)

    async def test_gallery_and_image_carousel_return_to_the_original_building_page(self):
        self.services.villages.get_entry.return_value["body"] = "Описание больницы. " * 1000
        await handle_village_callback(self.message, self.services, 102, "vbdetail", ["7", "44", "description", "2"])
        self.adopt_output()
        with editing_message(self.message):
            await handle_attachment_callback(self.message, self.services, 102, "gallery", ["b", "44"])
        self.assertIn("sw:vbdetail:7:44:description:2", self.callbacks(self.message.edit_text))
        self.adopt_output()
        self.services.attachments.get.return_value = self.images[1]
        with editing_message(self.message):
            await handle_attachment_callback(self.message, self.services, 102, "file", ["2"])
        self.adopt_output()
        with editing_message(self.message):
            await handle_attachment_callback(self.message, self.services, 102, "gallery", ["b", "44"])
        self.assertIn("sw:vbdetail:7:44:description:2", self.callbacks(self.message.edit_text))

    async def test_editor_gallery_returns_to_editor(self):
        self.current_building_card()
        self.state.revision = 1
        with editing_message(self.message):
            await _input(self.message, self.services, 102, self.state.payload, "name", "Название", self.state)
        self.adopt_output()
        with editing_message(self.message):
            await handle_attachment_callback(self.message, self.services, 102, "gallery", ["b", "44"])
        self.assertIn("sw:vmedit:7:buildings:44", self.callbacks(self.message.edit_text))

    async def test_upload_done_retains_the_original_page_after_user_message(self):
        self.services.villages.get_entry.return_value["body"] = "Описание больницы. " * 1000
        await handle_village_callback(self.message, self.services, 102, "vbdetail", ["7", "44", "description", "2"])
        self.adopt_output()
        self.state.revision = 1
        with editing_message(self.message):
            await handle_attachment_callback(self.message, self.services, 102, "fileadd", ["b", "44"])
        payload = self.services.conversations.set.call_args.kwargs["payload"]
        self.assertEqual("sw:vbdetail:7:44:description:2", payload["return_to"])
        self.message.rich_message = None
        upload = SimpleNamespace(step="attachment_upload", payload=payload)
        await choose_attachment(self.message, self.services, 102, upload, "done")
        self.assertIn("sw:vbdetail:7:44:description:2", self.callbacks())

    async def test_foreign_building_or_village_origin_falls_back_to_canonical_back(self):
        for origin in (
            "sw:ventry:7:buildings:99:2",
            "sw:ventry:8:buildings:44:2",
            "sw:sec:44:overview:0",
            "sw:ventry:7:buildings:44:-1",
            "sw:approve:1:0",
        ):
            with self.subTest(origin=origin):
                await show_gallery(self.message, self.services, 102, "building", 44, return_to=origin)
                self.assertIn("sw:vmedit:7:buildings:44", self.callbacks())
                self.assertNotIn(origin, self.callbacks())

    async def test_editor_gallery_shows_images_after_clean_draft_is_closed(self):
        await choose_village_management(self.message, self.services, 102, self.state, "files")
        self.assert_all_images()
        self.services.conversations.clear.assert_awaited_once_with(telegram_id=102)

    async def test_editor_gallery_preserves_unsaved_changes(self):
        self.state.payload["changes"] = {"name": "Новое название"}
        with self.assertRaises(ApplicationValidationError):
            await choose_village_management(self.message, self.services, 102, self.state, "files")
        self.assertEqual({"name": "Новое название"}, self.state.payload["changes"])
        self.services.conversations.clear.assert_not_awaited()
        self.services.attachments.list_for_target.assert_not_awaited()
        self.message.answer_media_group.assert_not_awaited()

    async def test_upload_done_reopens_building_gallery_with_all_images(self):
        self.state.step = "attachment_upload"
        self.state.payload = {"target_kind": "building", "target_id": 44}
        await choose_attachment(self.message, self.services, 102, self.state, "done")
        self.assert_all_images()

    async def test_cancelling_building_upload_reopens_gallery_with_all_images(self):
        self.state.step = "attachment_upload"
        self.state.payload = {"target_kind": "building", "target_id": 44}
        with editing_message(self.message):
            await _cancel_input(self.message, self.services, 102, [])
        self.assert_all_images()
        self.assertIn("sw:vmedit:7:buildings:44", self.callbacks())
        self.services.conversations.clear.assert_awaited_once_with(telegram_id=102)

    async def test_file_card_and_deletion_receipt_return_to_image_gallery(self):
        await handle_attachment_callback(self.message, self.services, 102, "file", ["4"])
        self.assertIn("sw:gallery:b:44", self.callbacks())
        self.state.step = "attachment_choice"
        self.state.payload = {"attachment_id": 4, "target_kind": "building", "target_id": 44}
        await choose_attachment(self.message, self.services, 102, self.state, "delete")
        self.assertIn("sw:gallery:b:44", self.callbacks(self.message.answer))
