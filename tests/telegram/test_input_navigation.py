"""Navigation distinguishes browsing from input and returns to the edited entity."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from sw_bot.interfaces.telegram.dossier_pages import dossier_page
from sw_bot.interfaces.telegram.handlers import application
from sw_bot.interfaces.telegram.handlers.form_common import choose_state
from sw_bot.interfaces.telegram.style import card
from tests.telegram import test_form_cancellation as fixture


class InputNavigationTests(unittest.IsolatedAsyncioTestCase):
    setUp = fixture.FormCancellationTests.setUp

    async def test_start_does_not_call_a_browser_unfinished_input(self):
        self.message.from_user = SimpleNamespace(id=102, username=None, first_name="Админ", last_name=None)
        await self.services.conversations.set(telegram_id=102, step="character_browser", payload={})
        self.services.identity.get_onboarding_state = AsyncMock(return_value=SimpleNamespace(state="active"))
        await application.show_start(self.message, self.services)
        self.assertNotIn("Незавершённый ввод", "\n".join(text for text, _ in self.message.answers))

    async def test_cancel_village_editor_returns_to_the_village(self):
        await self.services.conversations.set(
            telegram_id=102,
            step="village_manage_input",
            payload={"village_id": 1, "section": "profile", "field": "description"},
        )
        await application._cancel_input(self.message, self.services, 102, [])
        text, kwargs = self.message.answers[-1]
        self.assertIn("Коноха", text)
        labels = [b.text for row in kwargs["reply_markup"].inline_keyboard for b in row]
        self.assertNotIn("Архив персонажей", labels)

    async def test_cancel_without_a_form_opens_the_main_menu_without_archive(self):
        await application._cancel_input(self.message, self.services, 102, [])
        _, kwargs = self.message.answers[-1]
        labels = [button.text for row in kwargs["reply_markup"].keyboard for button in row]
        self.assertIn("Мой персонаж", labels)
        self.assertNotIn("Архив персонажей", labels)

    async def test_start_names_the_actual_input_and_offers_to_resume_it(self):
        self.message.from_user = SimpleNamespace(id=102, username=None, first_name="Админ", last_name=None)
        self.services.identity.get_onboarding_state = AsyncMock(return_value=SimpleNamespace(state="active"))
        await self.services.conversations.set(
            telegram_id=102, step="village_manage_input", payload={"village_id": 1, "field": "description"}
        )
        await application.show_start(self.message, self.services)
        text, kwargs = self.message.answers[-1]
        self.assertIn("Коноха", text)
        self.assertIn("Описание", text)
        self.assertIn("Продолжить заполнение", [b.text for row in kwargs["reply_markup"].inline_keyboard for b in row])

    async def test_resume_repeats_the_current_prompt_and_choices(self):
        state = await choose_state(
            self.message,
            self.services,
            102,
            "village_manage_input",
            {"village_id": 1, "field": "description"},
            "Пришлите новое описание деревни.",
            [],
            title="Описание Конохи",
        )
        self.message.answers.clear()
        await application.on_callback(
            SimpleNamespace(
                message=self.message,
                from_user=self.message.from_user,
                data=f"sw:resume:{state.draft_id}:{state.revision}",
                answer=AsyncMock(),
            ),
            self.services,
        )
        self.assertIn("Пришлите новое описание деревни.", self.message.answers[-1][0])

    async def test_village_export_is_available_through_real_callbacks(self):
        import json

        self.message.answer_document = AsyncMock()
        for callback in ("sw:vexport:1", "sw:vexport:1:json"):
            await application.on_callback(
                SimpleNamespace(
                    message=self.message, from_user=self.message.from_user, data=callback, answer=AsyncMock()
                ),
                self.services,
            )
        document = self.message.answer_document.call_args.args[0]
        self.assertEqual(json.loads(document.data)["village"]["name"], "Коноха")

    async def test_resuming_does_not_expose_a_prompt_after_admin_rights_are_revoked(self):
        import sqlalchemy as sa

        from sw_bot.database import models as db
        from sw_bot.shared.errors.common import AccessDeniedError

        state = await choose_state(
            self.message,
            self.services,
            102,
            "village_manage_input",
            {"village_id": 1, "field": "description"},
            "Закрытое прежнее значение",
            [],
            title="Коноха",
        )
        with self.manager.engine.begin() as connection:
            connection.execute(sa.delete(db.VillageAdmin).where(db.VillageAdmin.user_id == 2))
        self.message.answers.clear()
        with self.assertRaises(AccessDeniedError):
            await application.on_callback(
                SimpleNamespace(
                    message=self.message,
                    from_user=self.message.from_user,
                    data=f"sw:resume:{state.draft_id}:{state.revision}",
                    answer=AsyncMock(),
                ),
                self.services,
            )
        self.assertEqual(self.message.answers, [])

    def test_paged_card_has_one_heading_and_one_icon(self):
        result, _ = dossier_page(
            card("Башня Касуми", "Эффект: наблюдение"), context="Деревня", page=0, callback="sw:test"
        )
        heading = result.partition("\n\n")[0]
        self.assertNotIn("\n", heading)
        self.assertEqual(heading.count("📋"), 1)
