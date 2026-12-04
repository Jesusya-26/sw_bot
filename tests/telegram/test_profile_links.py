"""Character overviews use source-post links and consistent label emphasis."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from sw_bot.bootstrap.services import create_services
from sw_bot.interfaces.telegram.dossier_view import render_dossier_category
from sw_bot.interfaces.telegram.handlers import forms
from sw_bot.interfaces.telegram.presentation import render_section
from tests.business import test_workflow as fixture
from tests.business.documents import MemoryDocumentStore
from tests.telegram.test_dossier_readability import bold_fragments


class ProfileLinkDisplayTests(unittest.TestCase):
    def test_legacy_profile_view_renders_each_post_as_text_without_python_list_syntax(self):
        text = render_section(
            "profile",
            {
                "name": "Куби",
                "origin_post_urls": ["https://example.org/1", "https://example.org/2"],
                "biography": "Архивная биография",
            },
        )
        self.assertIn("Пост о происхождении: https://example.org/1", text)
        self.assertNotIn("https://example.org/2", text)
        self.assertNotIn("['https://", text)
        self.assertNotIn("Архивная биография", text)

    def test_overview_shows_questionnaire_and_each_origin_post_instead_of_biography(self):
        text = render_dossier_category(
            "overview",
            {
                "profile": {
                    "name": "Куби",
                    "questionnaire_url": "https://t.me/c/123/41",
                    "origin_post_urls": ["https://t.me/c/123/42", "https://t.me/c/123/43"],
                    "biography": "Старое полное описание.",
                }
            },
        )
        self.assertIn("Анкета: https://t.me/c/123/41", text)
        self.assertIn("Пост о происхождении:", text)
        self.assertIn("https://t.me/c/123/42", text)
        self.assertNotIn("https://t.me/c/123/43", text)
        self.assertNotIn("Биография:", text)
        self.assertNotIn("Старое полное описание.", text)

    def test_genome_and_link_labels_are_bold_but_values_remain_plain(self):
        text = render_dossier_category(
            "overview",
            {
                "profile": {
                    "name": "Куби",
                    "questionnaire_url": "https://example.org/a",
                    "origin_post_urls": ["https://example.org/b"],
                },
                "development": {"genomes": [{"name": "Шаринган", "stage_name": "Два томоэ"}]},
            },
        )
        bold = bold_fragments(text)
        for label in ["Анкета:", "Пост о происхождении:", "Улучшенный геном:"]:
            self.assertIn(label, bold)
        self.assertFalse(any("https://" in fragment for fragment in bold))


class ProfileLinkFormTests(unittest.IsolatedAsyncioTestCase):
    manager: object

    def setUp(self):
        fixture.WorkflowTests.setUp(self)
        self.services = create_services(self.manager, documents=MemoryDocumentStore())
        self.message = SimpleNamespace(answer=AsyncMock())

    async def choose(self, label):
        buttons = [
            button for row in self.message.answer.call_args.kwargs["reply_markup"].inline_keyboard for button in row
        ]
        button = next(button for button in buttons if button.text == label)
        _, action, *parts = button.callback_data.split(":")
        await forms.handle_form_callback(self.message, self.services, 101, action, parts)

    async def test_player_submits_exactly_one_origin_link_as_a_profile_change(self):
        await forms.handle_form_callback(self.message, self.services, 101, "profile", ["11"])
        labels = [
            button.text
            for row in self.message.answer.call_args.kwargs["reply_markup"].inline_keyboard
            for button in row
        ]
        self.assertNotIn("Биография", labels)
        await self.choose("Пост о происхождении")
        self.assertIn("одну ссылку", self.message.answer.call_args.args[0])
        state = await self.services.conversations.get(telegram_id=101)
        self.message.text = "https://t.me/c/123/42"
        await forms.handle_form_message(self.message, self.services, 101, state)
        await self.choose("Предпросмотр и отправка")
        await self.choose("Отправить заявку")
        request = (await self.services.requests.list_my_requests(telegram_id=101))[0]
        self.assertEqual(request.payload["origin_post_urls"], ["https://t.me/c/123/42"])
