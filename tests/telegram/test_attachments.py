"""Attachment flows keep uploads scoped, bounded, and explicitly removable."""

from io import BytesIO
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.application.ports.documents import DocumentStorageError
from sw_bot.bootstrap.services import create_services
from sw_bot.interfaces.telegram.handlers import forms
from sw_bot.interfaces.telegram.handlers.application import on_callback
from tests.business import test_workflow as fixture
from tests.business.documents import MemoryDocumentStore


class AttachmentFlowTests(IsolatedAsyncioTestCase):
    def setUp(self):
        fixture.WorkflowTests.setUp(self)
        composed = create_services(self.manager, documents=MemoryDocumentStore())
        self.file = SimpleNamespace(
            attachment_id=1,
            target_kind="character",
            target_id=11,
            file_name="заметки.txt",
            media_type="text/plain",
            byte_size=5,
            is_image=False,
            is_main=False,
            can_manage=True,
        )
        self.page = SimpleNamespace(
            items=(self.file,),
            target_name="Куби",
            can_manage=True,
            main_attachment_id=None,
            has_more=False,
            next_cursor=None,
        )
        self.attachments = SimpleNamespace(
            get_main=AsyncMock(return_value=None),
            list_for_target=AsyncMock(return_value=self.page),
            get=AsyncMock(return_value=self.file),
            upload=AsyncMock(return_value=self.file),
            delete=AsyncMock(),
            set_main=AsyncMock(),
            download=AsyncMock(return_value=SimpleNamespace(attachment=self.file, content=b"hello")),
        )
        self.services = SimpleNamespace(**{**vars(composed), "attachments": self.attachments})
        self.message = SimpleNamespace(
            answer=AsyncMock(),
            answer_document=AsyncMock(),
            answer_photo=AsyncMock(),
            answer_media_group=AsyncMock(),
            text=None,
            document=None,
            photo=None,
            chat=SimpleNamespace(id=101),
            message_id=900,
            bot=SimpleNamespace(download=AsyncMock(return_value=BytesIO(b"hello"))),
        )

    def buttons(self):
        return [
            button for row in self.message.answer.call_args.kwargs["reply_markup"].inline_keyboard for button in row
        ]

    async def route(self, action, parts):
        self.assertTrue(await forms.handle_form_callback(self.message, self.services, 101, action, parts))

    async def choose(self, text):
        button = next(button for button in self.buttons() if button.text == text)
        _, action, *parts = button.callback_data.split(":")
        await self.route(action, parts)

    async def test_gallery_read_only_hides_upload_and_keeps_back(self):
        self.page.can_manage = False
        await self.route("files", ["c", "11", "all", "0"])
        labels = [button.text for button in self.buttons()]
        self.assertNotIn("Добавить файл", labels)
        self.assertIn("К персонажу", labels)
        self.assertEqual(
            "sw:char:11", next(button.callback_data for button in self.buttons() if button.text == "К персонажу")
        )

    async def test_document_upload_persists_until_done_and_retries_use_message_key(self):
        await self.route("fileadd", ["c", "11"])
        state = await self.services.conversations.get(telegram_id=101)
        self.assertEqual("attachment_upload", state.step)
        self.message.document = SimpleNamespace(file_id="telegram-file", file_name="заметки.txt", file_size=5)
        self.assertTrue(await forms.handle_form_message(self.message, self.services, 101, state))
        self.message.message_id += 1
        self.assertTrue(await forms.handle_form_message(self.message, self.services, 101, state))
        arguments = self.attachments.upload.call_args_list
        self.assertEqual(b"hello", arguments[0].kwargs["content"])
        self.assertEqual(arguments[0].kwargs["submission_key"], arguments[1].kwargs["submission_key"])
        self.assertEqual("attachment_upload", (await self.services.conversations.get(telegram_id=101)).step)
        await self.choose("Готово")
        self.assertIsNone(await self.services.conversations.get(telegram_id=101))

    async def test_oversized_file_is_rejected_before_download(self):
        await self.route("fileadd", ["c", "11"])
        state = await self.services.conversations.get(telegram_id=101)
        self.message.document = SimpleNamespace(file_id="big", file_name="big.zip", file_size=10 * 1024 * 1024 + 1)
        with self.assertRaises(ApplicationValidationError):
            await forms.handle_form_message(self.message, self.services, 101, state)
        self.message.bot.download.assert_not_awaited()
        self.attachments.upload.assert_not_awaited()

    async def test_delete_requires_confirmation_and_cancel_preserves_file(self):
        await self.route("filedelete", ["1"])
        self.attachments.delete.assert_not_awaited()
        await self.choose("Отмена")
        self.attachments.delete.assert_not_awaited()
        await self.route("filedelete", ["1"])
        await self.choose("Удалить")
        self.attachments.delete.assert_awaited_once_with(telegram_id=101, attachment_id=1)

    async def test_download_sends_original_as_document(self):
        await self.route("fileget", ["1"])
        self.assertEqual(b"hello", self.message.answer_document.call_args.kwargs["document"].data)
        self.message.answer_photo.assert_not_awaited()

    async def test_village_navigation_closes_previous_upload_target(self):
        await self.route("fileadd", ["c", "11"])
        self.message.chat.type = "private"
        query = SimpleNamespace(
            message=self.message,
            from_user=SimpleNamespace(id=101),
            data="sw:ventry:7:buildings:2:0",
            answer=AsyncMock(),
        )
        with patch(
            "sw_bot.interfaces.telegram.handlers.application.handle_form_callback", AsyncMock(return_value=True)
        ):
            await on_callback(query, self.services)
        self.assertIsNone(await self.services.conversations.get(telegram_id=101))

    async def test_building_manager_can_return_to_editor_for_inactive_buildings(self):
        self.page.village_id = 7
        await self.route("files", ["b", "44", "all", "0"])
        button = next(button for button in self.buttons() if button.text == "К сооружению")
        self.assertEqual("sw:vmedit:7:buildings:44", button.callback_data)

    async def test_storage_failure_can_be_retried_by_resending_file(self):
        await self.route("fileadd", ["c", "11"])
        state = await self.services.conversations.get(telegram_id=101)
        self.message.document = SimpleNamespace(file_id="telegram-file", file_name="заметки.txt", file_size=5)
        self.attachments.upload.side_effect = [DocumentStorageError(), self.file]
        await forms.handle_form_message(self.message, self.services, 101, state)
        self.assertEqual(state.revision, (await self.services.conversations.get(telegram_id=101)).revision)
        self.message.message_id += 1
        await forms.handle_form_message(self.message, self.services, 101, state)
        first, second = self.attachments.upload.call_args_list
        self.assertEqual(first.kwargs["submission_key"], second.kwargs["submission_key"])

    async def test_photo_resend_retains_generated_filename_and_upload_key(self):
        await self.route("fileadd", ["c", "11"])
        state = await self.services.conversations.get(telegram_id=101)
        self.message.photo = [SimpleNamespace(file_id="photo", file_size=5)]
        await forms.handle_form_message(self.message, self.services, 101, state)
        self.message.message_id += 1
        await forms.handle_form_message(self.message, self.services, 101, state)
        first, second = self.attachments.upload.call_args_list
        self.assertEqual(first.kwargs["filename"], second.kwargs["filename"])
        self.assertEqual(first.kwargs["submission_key"], second.kwargs["submission_key"])
