"""Moderators choose meaningful records instead of resolving every source occurrence."""

import unittest
from copy import deepcopy

from sw_bot.interfaces.telegram.handlers import review_catalogs
from sw_bot.interfaces.telegram.handlers.forms import handle_form_message
from tests.business.test_catalog_batch import CatalogFixture
from tests.telegram.test_import_flow import Message


class CatalogWorkflowImprovementTests(CatalogFixture, unittest.IsolatedAsyncioTestCase):
    async def state(self):
        return await self.services.conversations.get(telegram_id=102)

    async def pick(self, message, label):
        buttons = [b for row in message.answers[-1][1]["reply_markup"].inline_keyboard for b in row]
        button = next(b for b in buttons if label in b.text)
        state = await self.state()
        choice = state.payload["choices"][int(button.callback_data.split(":")[-1])]
        from sw_bot.interfaces.telegram.handlers.forms import form_choice

        await form_choice(message, self.services, 102, state, choice)

    async def test_author_signature_offers_imported_character_without_creating_a_catalog_author(self):
        request, card = await self.prepared(
            [
                {
                    "key": "one",
                    "name": "Кунай",
                    "modifications": [
                        {
                            "name": "Закалка",
                            "description": "Постоянный эффект",
                            "modification_type": "craft",
                            "author": "Куби (Нин=3)",
                        }
                    ],
                }
            ]
        )
        snapshot = deepcopy(card.snapshot)
        snapshot["profile"]["name"] = "Куби Номи"
        await self.services.moderation.save_review_draft(
            telegram_id=102, request_id=request.request_id, snapshot=snapshot, expected_version=card.version
        )
        refs = await self.services.catalogs.list_references(telegram_id=102, request_id=request.request_id)
        reference = next(ref for ref in refs if ref["kind"] == "author")
        message = Message()
        await review_catalogs.reference_matches(
            message, self.services, 102, {"request_id": request.request_id, "reference": reference}
        )
        self.assertNotIn("self_name", message.answers[-1][0])
        await self.pick(message, "Владелец этого досье")
        self.assertIn("Куби Номи", message.answers[-1][0])
        self.assertIn("Куби (Нин=3)", message.answers[-1][0])
        await self.pick(message, "Применить")
        preview = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        self.assertEqual(preview.resolutions[reference["path"]], {"self": True})

    async def test_unique_pendant_can_be_confirmed_with_unknown_price(self):
        request, _ = await self.prepared(
            [{"key": "pendant", "name": "Странный кулон", "quantity": "1", "location": "equipped", "weight": "1"}]
        )
        refs = await self.services.catalogs.list_references(telegram_id=102, request_id=request.request_id)
        message = Message()
        await review_catalogs.reference_matches(
            message,
            self.services,
            102,
            {"request_id": request.request_id, "reference": next(ref for ref in refs if ref["kind"] == "item")},
        )
        await self.pick(message, "Уникальный предмет / спецзаказ")
        message.text = (
            "Вид: уникальный\nНазвание: Странный кулон\nОписание: Памятное украшение\n"
            "Эффект: нет\nКатегория: другое\nВес: 1\nМожно надевать: да\nГруппа: нет\nКонтейнер: нет"
        )
        self.assertTrue(await handle_form_message(message, self.services, 102, await self.state()))
        await self.pick(message, "Улучшения верны")
        await self.pick(message, "Сохранить определение и улучшения")
        preview = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        self.assertTrue(preview.can_approve, preview.issues)
        metadata = preview.resolutions["inventory.0.name"]["metadata"]
        self.assertEqual(metadata["catalog_kind"], "unique")
        self.assertIsNone(metadata.get("price_ryo"))

    async def test_multiple_kinds_start_with_sections_and_count_groups(self):
        request, card = await self.prepared()
        snapshot = deepcopy(card.snapshot)
        snapshot["techniques"] = [{"kind": "combat", "name": "Вспышка", "rank": "B", "description": "Полное описание"}]
        await self.services.moderation.save_review_draft(
            telegram_id=102, request_id=request.request_id, snapshot=snapshot, expected_version=card.version
        )
        message = Message()
        await review_catalogs.references(message, self.services, 102, request.request_id)
        labels = [b.text for row in message.answers[-1][1]["reply_markup"].inline_keyboard for b in row]
        self.assertTrue(any("Предметы" in label for label in labels))
        self.assertTrue(any("Боевые техники" in label for label in labels))
        self.assertFalse(any("Кунай" in label for label in labels))
        await self.pick(message, "Боевые техники")
        self.assertTrue(
            any("Вспышка" in b.text for row in message.answers[-1][1]["reply_markup"].inline_keyboard for b in row)
        )
        await self.pick(message, "Вспышка")
        self.assertIn("Исходное название: Вспышка", message.answers[-1][0])
