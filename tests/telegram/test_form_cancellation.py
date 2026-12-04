"""Leaving a moderation input returns to its request and invalidates typed answers."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import sqlalchemy as sa

from sw_bot.application.errors import ConflictError
from sw_bot.bootstrap.services import create_services
from sw_bot.database import models as db
from sw_bot.interfaces.telegram.handlers import application, forms
from sw_bot.interfaces.telegram.handlers.form_common import state_set
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business.documents import MemoryDocumentStore
from tests.business.registration import seed_approved_registration
from tests.business.storage import SqlManager
from tests.telegram.test_import_flow import Message


class FormCancellationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.services = create_services(self.manager, documents=MemoryDocumentStore())
        self.message = Message()
        self.message.chat = SimpleNamespace(type="private", id=102)
        self.message.from_user = SimpleNamespace(id=102)
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.TelegramUser), [{"user_id": 1, "telegram_id": 101}, {"user_id": 2, "telegram_id": 102}]
            )
            connection.execute(sa.insert(db.Village).values(village_id=1, code="konoha", name="Коноха"))
            connection.execute(sa.insert(db.VillageAdmin).values(user_id=2, village_id=1))
            connection.execute(sa.insert(db.Rank).values(rank_id=1, code="genin", name="Генин", sort_order=1))
            seed_approved_registration(connection, owner_user_id=1, village_id=1, reviewer_user_id=2)

    async def request(self):
        draft = await self.services.dossiers.start_import(telegram_id=101)
        await self.services.dossiers.add_source(
            telegram_id=101, draft_id=draft.draft_id, text="Имя: Тестовый персонаж\nДеревня: Коноха\nРанг: Генин"
        )
        await self.services.dossiers.parse_source(telegram_id=101, draft_id=draft.draft_id)
        return await self.services.dossiers.submit_import(telegram_id=101, draft_id=draft.draft_id)

    async def callback(self, data):
        query = SimpleNamespace(message=self.message, from_user=self.message.from_user, data=data, answer=AsyncMock())
        await application.on_callback(query, self.services)

    def button(self, label):
        for _, kwargs in reversed(self.message.answers):
            for row in getattr(kwargs.get("reply_markup"), "inline_keyboard", []):
                for button in row:
                    if button.text == label:
                        return button.callback_data
        raise AssertionError(f"Missing button {label}")

    async def start_text_input(self, request):
        preview = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        return await state_set(
            self.services,
            102,
            "review_text",
            {
                "request_id": request.request_id,
                "version": preview.version,
                "snapshot": preview.snapshot,
                "field": "profile.name",
            },
        )

    async def test_review_choices_have_back_to_request_and_revision_bound_cancel(self):
        request = await self.request()
        await forms.handle_form_callback(self.message, self.services, 102, "redit", [str(request.request_id), "0"])
        state = await self.services.conversations.get(telegram_id=102)

        self.assertEqual(self.button("Назад"), f"sw:review:{request.request_id}")
        self.assertEqual(self.button("Отменить ввод"), f"sw:reset:{state.draft_id}:{state.revision}")

    async def test_cancelling_review_input_renders_current_request_and_discards_text_state(self):
        request = await self.request()
        await self.start_text_input(request)

        await self.callback("sw:reset")

        self.assertIsNone(await self.services.conversations.get(telegram_id=102))
        self.assertIn(f"Рассмотрение заявки №{request.request_id}", self.message.answers[-1][0])
        self.assertEqual(self.button("Исходник"), f"sw:rsources:{request.request_id}")
        self.message.text = "Текст после отмены"
        await application.on_message(self.message, self.services)
        preview = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        self.assertEqual(preview.snapshot["profile"]["name"], "Тестовый персонаж")

    async def test_returning_to_review_clears_an_unsubmitted_field_input(self):
        request = await self.request()
        await self.start_text_input(request)

        await self.callback(f"sw:review:{request.request_id}")

        self.assertIsNone(await self.services.conversations.get(telegram_id=102))
        self.assertIn(f"Рассмотрение заявки №{request.request_id}", self.message.answers[-1][0])

    async def test_opening_request_menu_also_leaves_an_unsubmitted_review_input(self):
        request = await self.request()
        await self.start_text_input(request)
        self.message.text = "Мои заявки"

        await application.on_message(self.message, self.services)

        self.assertIsNone(await self.services.conversations.get(telegram_id=102))
        self.assertIn("Мои заявки", self.message.answers[-1][0])

    async def test_review_effect_text_has_contextual_back_and_bound_cancel(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.Character).values(
                    character_id=1,
                    user_id=1,
                    name="Тестовый персонаж",
                    village_id=1,
                    rank_id=1,
                    status="active",
                    is_active=True,
                )
            )
        request = await self.services.posts.submit_post(
            telegram_id=101,
            character_id=1,
            url="https://example.org/post",
            post_type="solo",
            submission_key="effect-controls",
        )
        await self.callback(f"sw:reffects:{request.request_id}")

        await self.callback(self.button("Рё"))

        state = await self.services.conversations.get(telegram_id=102)
        self.assertEqual(state.step, "effect_text")
        self.assertIsNotNone(self.message.answers[-1][1]["reply_markup"])
        current_buttons = [
            button.callback_data
            for row in self.message.answers[-1][1]["reply_markup"].inline_keyboard
            for button in row
        ]
        self.assertIn(f"sw:review:{request.request_id}", current_buttons)
        self.assertIn(f"sw:reset:{state.draft_id}:{state.revision}", current_buttons)

    async def test_stale_cancel_cannot_close_a_newer_form(self):
        request = await self.request()
        previous = await self.start_text_input(request)
        current = await state_set(self.services, 102, "reject_reason", previous.payload, previous)

        with self.assertRaises(ConflictError):
            await self.callback(f"sw:reset:{previous.draft_id}:{previous.revision}")

        persisted = await self.services.conversations.get(telegram_id=102)
        self.assertEqual(persisted.revision, current.revision)
        self.assertEqual(persisted.step, "reject_reason")

    async def test_cancel_returns_latest_review_instead_of_restoring_a_stale_snapshot(self):
        request = await self.request()
        previous = await self.start_text_input(request)
        snapshot = previous.payload["snapshot"]
        snapshot["profile"]["name"] = "Обновлённый персонаж"
        await self.services.moderation.save_review_draft(
            telegram_id=102,
            request_id=request.request_id,
            snapshot=snapshot,
            expected_version=previous.payload["version"],
        )

        await self.callback("sw:reset")

        self.assertIsNone(await self.services.conversations.get(telegram_id=102))
        self.assertIn("Обновлённый персонаж", self.message.answers[-1][0])

    async def test_cancel_rechecks_current_review_access_after_leaving_input(self):
        request = await self.request()
        await self.start_text_input(request)
        with self.manager.engine.begin() as connection:
            connection.execute(sa.delete(db.VillageAdmin))

        with self.assertRaises(AccessDeniedError):
            await self.callback("sw:reset")

        self.assertIsNone(await self.services.conversations.get(telegram_id=102))
        self.assertEqual(self.message.answers, [])


if __name__ == "__main__":
    unittest.main()
