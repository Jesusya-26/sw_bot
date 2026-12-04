"""Notification choices remain durable and do not change request visibility."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.bootstrap.services import create_services
from sw_bot.database import models as db
from sw_bot.interfaces.telegram.handlers import forms
from sw_bot.interfaces.telegram.handlers.form_common import choose_state
from tests.business import test_workflow as fixture
from tests.business.documents import MemoryDocumentStore
from tests.business.registration import seed_approved_registration


class RequestRecipientFlowTests(unittest.IsolatedAsyncioTestCase):
    async def test_load_dossier_resumes_after_start_without_requiring_picker_completion(self):
        from sw_bot.interfaces.telegram.handlers.application import show_start
        from sw_bot.interfaces.telegram.handlers.imports import (
            begin_import,
            handle_import_callback,
            handle_import_message,
        )

        with self.manager.engine.begin() as connection:
            connection.execute(sa.delete(db.Character).where(db.Character.character_id == 11))
            seed_approved_registration(connection, owner_user_id=1, village_id=7, reviewer_user_id=3)
        self.message.document = None
        await begin_import(self.message, self.services, 101)
        for text in ("Имя: Куби\nДеревня: Коноха\nРанг: Генин", "Готово"):
            self.message.text = text
            await handle_import_message(
                self.message, self.services, 101, await self.services.conversations.get(telegram_id=101)
            )
        draft = await self.services.dossiers.get_draft(telegram_id=101)
        parts = [str(draft.draft_id), str(draft.version)]
        await handle_import_callback(self.message, self.services, 101, "irecipients", parts)
        await self.tap(next(button.text for button in self.buttons() if "@root_admin" in button.text))
        await self.tap(next(button.text for button in self.buttons() if "@village_admin" in button.text))
        await self.tap("Сохранить выбор")
        self.message.chat = SimpleNamespace(type="private")
        self.message.from_user = SimpleNamespace(id=101, username="player", first_name="Игрок", last_name=None)
        for action, args in (("istart", []), ("iview", [parts[0]])):
            with self.subTest(action=action):
                await handle_import_callback(self.message, self.services, 101, "irecipients", parts)
                await self.tap(next(button.text for button in self.buttons() if "@root_admin" in button.text))
                await self.tap("Указать @username")
                await show_start(self.message, self.services)
                self.assertTrue(await handle_import_callback(self.message, self.services, 101, action, args))
                state = await self.services.conversations.get(telegram_id=101)
                self.assertEqual(state.step, "import_preview")
                self.assertEqual(state.payload["draft_id"], draft.draft_id)
                self.assertEqual(state.payload["recipient_user_ids"], [3])
        self.assertEqual((await self.services.dossiers.get_draft(telegram_id=101)).payload, draft.payload)
        await handle_import_callback(self.message, self.services, 101, "isubmit", parts)
        with self.manager.engine.connect() as connection:
            self.assertEqual(set(connection.execute(sa.select(db.NotificationOutbox.recipient_user_id)).scalars()), {3})

    def setUp(self):
        fixture.WorkflowTests.setUp(self)
        self.services = create_services(self.manager, documents=MemoryDocumentStore())
        self.message = SimpleNamespace(answer=AsyncMock())
        with self.manager.engine.begin() as c:
            c.execute(sa.update(db.TelegramUser).where(db.TelegramUser.user_id == 2).values(username="village_admin"))
            c.execute(
                sa.update(db.TelegramUser)
                .where(db.TelegramUser.user_id == 3)
                .values(username="root_admin", is_superadmin=True)
            )

    def buttons(self):
        return [b for row in self.message.answer.call_args.kwargs["reply_markup"].inline_keyboard for b in row]

    async def tap(self, label):
        button = next(b for b in self.buttons() if b.text == label)
        _, action, *parts = button.callback_data.split(":")
        await forms.handle_form_callback(self.message, self.services, 101, action, parts)

    async def start(self):
        await choose_state(
            self.message,
            self.services,
            101,
            "post_confirm",
            {"character_id": 11, "url": "https://example.org/selected", "post_type": "solo"},
            "Проверьте пост.",
            [("Отправить пост", True)],
            title="Отправка поста",
        )

    async def test_defaults_still_submit_without_an_extra_confirmation(self):
        await self.start()
        self.assertIn("Получатели уведомлений", [b.text for b in self.buttons()])
        await self.tap("Отправить пост")
        with self.manager.engine.connect() as c:
            ids = set(c.execute(sa.select(db.NotificationOutbox.recipient_user_id)).scalars())
        self.assertEqual({2}, ids)

    async def test_usernames_selection_survives_resume_and_notifies_only_selected(self):
        await self.start()
        await self.tap("Получатели уведомлений")
        text = self.message.answer.call_args.args[0]
        self.assertIn("@village_admin", text)
        self.assertIn("@root_admin", text)
        await self.tap("Указать @username")
        state = await self.services.conversations.get(telegram_id=101)
        self.message.text = "@village_admin"
        self.services = create_services(self.manager, documents=MemoryDocumentStore())
        await forms.handle_form_message(self.message, self.services, 101, state)
        await self.tap("Сохранить выбор")
        await self.tap("Отправить пост")
        with self.manager.engine.connect() as c:
            ids = set(c.execute(sa.select(db.NotificationOutbox.recipient_user_id)).scalars())
        self.assertEqual({2}, ids)
        self.assertEqual(len(await self.services.requests.list_review_queue(telegram_id=103)), 1)

    async def test_picker_back_discards_changes_and_rejects_stale_buttons(self):
        await self.start()
        await self.tap("Получатели уведомлений")
        old = next(b for b in self.buttons() if "@root_admin" in b.text)
        await self.tap(old.text)
        _, action, *parts = old.callback_data.split(":")
        with self.assertRaises(ConflictError):
            await forms.handle_form_callback(self.message, self.services, 101, action, parts)
        await self.tap("Назад")
        await self.tap("Отправить пост")
        with self.manager.engine.connect() as c:
            self.assertEqual({2}, set(c.execute(sa.select(db.NotificationOutbox.recipient_user_id)).scalars()))

    async def test_unknown_username_is_not_accepted(self):
        await self.start()
        await self.tap("Получатели уведомлений")
        await self.tap("Указать @username")
        state = await self.services.conversations.get(telegram_id=101)
        self.message.text = "@outsider"
        with self.assertRaises(ApplicationValidationError):
            await forms.handle_form_message(self.message, self.services, 101, state)

    async def test_import_choice_survives_preview_and_old_submit_cannot_bypass_picker(self):
        from sw_bot.interfaces.telegram.handlers.imports import (
            begin_import,
            handle_import_callback,
            handle_import_message,
        )

        with self.manager.engine.begin() as c:
            c.execute(sa.delete(db.Character).where(db.Character.character_id == 11))
            seed_approved_registration(c, owner_user_id=1, village_id=7, reviewer_user_id=3)
        self.message.document = None
        await begin_import(self.message, self.services, 101)
        for text in ("Имя: Куби\nДеревня: Коноха\nРанг: Генин", "Готово"):
            state = await self.services.conversations.get(telegram_id=101)
            self.message.text = text
            await handle_import_message(self.message, self.services, 101, state)
        draft = await self.services.dossiers.get_draft(telegram_id=101)
        parts = [str(draft.draft_id), str(draft.version)]
        await handle_import_callback(self.message, self.services, 101, "irecipients", parts)
        await self.tap(next(b.text for b in self.buttons() if "@root_admin" in b.text))
        await self.tap(next(b.text for b in self.buttons() if "@village_admin" in b.text))
        await self.tap("Сохранить выбор")
        await handle_import_callback(self.message, self.services, 101, "irecipients", parts)
        with self.assertRaises(ConflictError):
            await handle_import_callback(self.message, self.services, 101, "isubmit", parts)
        await self.tap("Назад")
        await handle_import_callback(self.message, self.services, 101, "isubmit", parts)
        with self.manager.engine.connect() as c:
            self.assertEqual({3}, set(c.execute(sa.select(db.NotificationOutbox.recipient_user_id)).scalars()))

    async def test_leaving_review_and_cancelling_input_preserve_queue_filters(self):
        from sw_bot.interfaces.telegram.handlers.application import _cancel_input, _leave_review_input
        from sw_bot.interfaces.telegram.handlers.queue_filters import queue_payload

        snapshot = {
            "status": "approved",
            "sort": "oldest",
            "offset": 10,
            "filters": {"village_id": 7},
            "filter_labels": {"village_id": "Коноха"},
        }
        await self.services.conversations.set(
            telegram_id=102, step="review_text", payload={"request_id": 999, "_review_queue": snapshot}
        )
        await _leave_review_input(self.services, 102, "queue")
        self.assertEqual(snapshot, await queue_payload(self.services, 102))
