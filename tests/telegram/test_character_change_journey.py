"""Character actions lead to compact, authorized proposal and export flows."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import sqlalchemy as sa

from sw_bot.bootstrap.services import create_services
from sw_bot.database import models as db
from sw_bot.interfaces.telegram.handlers import forms, navigation
from sw_bot.interfaces.telegram.handlers.form_posts import show_posts
from tests.business import test_workflow as workflow_fixture
from tests.business.documents import MemoryDocumentStore


class CharacterChangeJourneyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        workflow_fixture.WorkflowTests.setUp(self)
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(db.CharacterWallet).values(character_id=11, balance_ryo=0))
        self.services = create_services(self.manager, documents=MemoryDocumentStore())
        self.message = SimpleNamespace(answer=AsyncMock(), answer_document=AsyncMock())

    def buttons(self):
        return [
            button for row in self.message.answer.call_args.kwargs["reply_markup"].inline_keyboard for button in row
        ]

    async def choose(self, label):
        button = next(button for button in self.buttons() if button.text == label)
        _, action, *parts = button.callback_data.split(":")
        await forms.handle_form_callback(self.message, self.services, 101, action, parts)

    async def test_character_menu_surfaces_common_actions_and_groups_post_creation_under_posts(self):
        await navigation.character_card(self.message, self.services, 101, 11)
        labels = [button.text for button in self.buttons()]
        for label in ("Посты", "Изменить досье", "Галерея и файлы", "Экспорт досье", "Оформление досье"):
            self.assertEqual(labels.count(label), 1)
        for label in (
            "Добавить пост",
            "Отправить пост",
            "Исходное досье",
            "Последствия / начисление",
            "Ранг, клан, статус",
        ):
            self.assertNotIn(label, labels)
        await show_posts(self.message, self.services, 101, 11)
        self.assertIn("Добавить пост", [button.text for button in self.buttons()])

    async def test_profile_form_goes_from_editing_a_value_to_confirmation(self):
        await navigation.character_card(self.message, self.services, 101, 11)
        await self.choose("Изменить досье")
        await self.choose("Заполнить по кнопкам")
        await self.choose("Анкета")
        await self.choose("Возраст")
        await self.enter("19")
        await self.choose("Предпросмотр и отправка")
        self.assertIn("19", self.message.answer.call_args.args[0])
        await self.choose("Отправить заявку")
        (request,) = await self.services.requests.list_my_requests(telegram_id=101)
        self.assertEqual(request.payload["age"], 19)

    async def test_player_can_submit_a_change_without_a_post_from_category_buttons(self):
        handled = await forms.handle_form_callback(self.message, self.services, 101, "changes", ["11"])
        self.assertTrue(handled)
        await self.choose("Заполнить по кнопкам")
        await self.choose("Рё и репутация")
        await self.choose("Рё")
        state = await self.services.conversations.get(telegram_id=101)
        self.message.text = "+5"
        await forms.handle_form_message(self.message, self.services, 101, state)
        state = await self.services.conversations.get(telegram_id=101)
        self.message.text = "Награда за событие"
        await forms.handle_form_message(self.message, self.services, 101, state)
        await self.choose("Отправить заявку")
        requests = await self.services.requests.list_my_requests(telegram_id=101)
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0].status, "pending")
        self.assertEqual(requests[0].payload["effects"][0]["amount_ryo"], 5)
        self.assertIsNone(requests[0].payload["basis_post_id"])
        self.assertIsNone(await self.services.conversations.get(telegram_id=101))
        with self.manager.engine.connect() as connection:
            self.assertEqual(connection.execute(sa.select(db.CharacterWallet.balance_ryo)).scalar_one(), 0)

    async def enter(self, text):
        state = await self.services.conversations.get(telegram_id=101)
        self.message.text = text
        await forms.handle_form_message(self.message, self.services, 101, state)

    async def test_new_post_can_include_a_reviewed_change_in_the_same_submission(self):
        await forms.handle_form_callback(self.message, self.services, 101, "postnew", ["11"])
        await self.choose("Одиночный")
        links = ["https://example.org/new-post", "https://example.org/second-post"]
        await self.enter("\n".join(links))
        await self.choose("Добавить изменения досье")
        await self.choose("Рё")
        await self.enter("+9")
        await self.choose("Предпросмотр и отправка")
        await self.enter("За отыгрыш")
        await self.choose("Отправить заявку")
        request = (await self.services.requests.list_my_requests(telegram_id=101))[0]
        self.assertEqual(request.request_type, "post")
        self.assertEqual(request.payload["url"], "https://example.org/new-post")
        self.assertEqual(request.payload["post_urls"], links)
        self.assertEqual(request.payload["effects"][0]["amount_ryo"], 9)

    async def test_multiple_post_links_are_saved_as_one_review_with_separate_posts(self):
        links = [f"https://t.me/c/123456789/{index}" for index in range(1, 9)]
        await forms.handle_form_callback(self.message, self.services, 101, "postnew", ["11"])
        await self.choose("Одиночный")
        await self.enter(">".join(links) + ">")
        self.assertIn("\n".join(links), self.message.answer.call_args.args[0])
        await self.choose("Отправить пост")
        request = (await self.services.requests.list_my_requests(telegram_id=101))[0]
        self.assertEqual(links, request.payload["post_urls"])
        self.assertIn("\n".join(links), self.message.answer.call_args.args[0])
        await self.services.workflow.approve_request(telegram_id=102, request_id=request.request_id)
        with self.manager.engine.connect() as connection:
            stored = (
                connection.execute(
                    sa.select(db.CharacterPost.url)
                    .where(db.CharacterPost.source_request_id == request.request_id)
                    .order_by(db.CharacterPost.post_id)
                )
                .scalars()
                .all()
            )
        self.assertEqual(links, stored)

    async def test_admin_viewing_another_character_does_not_get_post_submission_button(self):
        await show_posts(self.message, self.services, 102, 11)
        self.assertNotIn("Добавить пост", [button.text for button in self.buttons()])

    async def test_presentation_mode_keeps_post_navigation_available(self):
        await self.services.identity.set_presentation_mode(telegram_id=101, enabled=True)
        await navigation.character_card(self.message, self.services, 101, 11)
        self.assertIn("Посты", [button.text for button in self.buttons()])
        await show_posts(self.message, self.services, 101, 11)
        self.assertIn("Добавить пост", [button.text for button in self.buttons()])

    async def test_export_picker_offers_pdf_first_and_alternate_formats(self):
        await forms.handle_form_callback(self.message, self.services, 101, "export", ["11"])
        self.assertEqual([button.text for button in self.buttons()][:3], ["PDF", "DOCX", "TXT"])
