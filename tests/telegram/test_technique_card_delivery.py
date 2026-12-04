"""Technique cards retain their source prose and stay whole across delivery paths."""

import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.interfaces.telegram.dossier_pages import dossier_page
from sw_bot.interfaces.telegram.dossier_view import render_dossier_category
from sw_bot.interfaces.telegram.handlers.form_catalog_admin import show_card
from sw_bot.interfaces.telegram.presentation import render_section
from sw_bot.interfaces.telegram.style import StyledText, card_blocks, formatted_parts
from sw_bot.interfaces.telegram.text import editing_message, send_text
from sw_bot.modules.catalogs.admin_contract import normalize_definition
from sw_bot.modules.economy.effect_handlers.feature import FeatureHandler


def utf16_length(text):
    return len(text.encode("utf-16-le")) // 2


def bold_fragments(part):
    encoded = part["text"].encode("utf-16-le")
    return [
        encoded[entity.offset * 2 : (entity.offset + entity.length) * 2].decode("utf-16-le")
        for entity in part["entities"]
        if entity.type == "bold"
    ]


class TechniqueCardDeliveryTests(unittest.IsolatedAsyncioTestCase):
    def test_source_example_bullets_keep_explicit_quote_and_heading_styles_only(self):
        body = "• Взять на слабо — (Атакующая)\nПримеры:\n• Не использовать СД\n• Не раскрывать СД"
        quote_start = body.index("Примеры:")
        source = StyledText(
            body,
            [(0, body.index("\n")), (quote_start, quote_start + len("Примеры:"))],
            literal_spans=[(0, len(body))],
            blockquote_spans=[(quote_start, len(body))],
        )
        part = formatted_parts(card_blocks("Социальные техники", [source]))[0]
        self.assertIn("Примеры:", bold_fragments(part))
        self.assertFalse(
            any("Не использовать" in fragment or "Не раскрывать" in fragment for fragment in bold_fragments(part))
        )
        quote = next(entity for entity in part["entities"] if entity.type == "blockquote")
        encoded = part["text"].encode("utf-16-le")
        self.assertEqual(
            encoded[quote.offset * 2 : (quote.offset + quote.length) * 2].decode("utf-16-le"), body[quote_start:]
        )

    def test_explicit_source_spans_survive_paging_and_use_utf16_entity_ranges(self):
        body = "• Социальная — (Защитная)\nЭффект: 🐱 две техники сразу <>&."
        start = body.index("две техники сразу")
        source = StyledText(body, [(0, body.index("\n")), (start, start + len("две техники сразу"))])
        text = card_blocks("Социальные техники", ["• Первая\n" + "Я" * 3000, source])
        parts = formatted_parts(text)
        self.assertIn("две техники сразу", bold_fragments(parts[-1]))
        self.assertIn("• Социальная — (Защитная)", bold_fragments(parts[-1]))
        page, _ = dossier_page(text, context="Досье", page=0, callback="sw:page")
        self.assertIn("две техники сразу", bold_fragments(formatted_parts(page)[0]))
        oversized = card_blocks(
            "Социальные техники",
            [
                StyledText(
                    "• Источник\n" + "🐱" * 2000 + "две техники сразу" + "Я" * 1000,
                    [(len("• Источник\n") + 2000, len("• Источник\n") + 2000 + len("две техники сразу"))],
                )
            ],
        )
        self.assertTrue(any("две техники сразу" in bold_fragments(part) for part in formatted_parts(oversized)))

    def test_maximum_size_cards_never_create_an_empty_separator_message(self):
        blocks = ["А" * 4096, "Б" * 4096]
        parts = formatted_parts(card_blocks("Техники", blocks))
        self.assertTrue(all(part["text"].strip() for part in parts))
        self.assertTrue(all(any(block in part["text"] for part in parts) for block in blocks))

    def renderers(self, rows, kind="combat"):
        return (
            render_dossier_category(kind, {"techniques": rows}),
            render_section("techniques", rows),
        )

    def test_all_attacks_show_a_bold_speed_label_with_no_invented_value(self):
        for speed, expected in ((None, "не указана"), ("fast", "Быстрая")):
            rows = [{"kind": "combat", "name": "Удар", "technique_type": "attack", "attack_speed": speed}]
            for text in self.renderers(rows):
                with self.subTest(speed=speed, text=text):
                    self.assertIn(f"Скорость: {expected}", text)
                    part = formatted_parts(text)[0]
                    self.assertIn("Скорость:", [value.strip() for value in bold_fragments(part)])
                    self.assertNotIn(expected, bold_fragments(part))

    def test_catalog_attack_metadata_is_used_by_every_card_renderer(self):
        rows = [
            {
                "kind": "combat",
                "name": "Удар",
                "description": "правило досье.",
                "catalog_entry": {
                    "technique_type": "attack",
                    "technique_subtype": "craft",
                    "attack_speed": "superfast",
                },
            }
        ]
        for text in self.renderers(rows):
            self.assertIn("Вид: Атакующая (Ремесло)", text)
            self.assertIn("Скорость: Супербыстрая", text)
            self.assertIn("Правило досье.", text)

    def test_classification_keeps_parent_and_subtype_on_one_line(self):
        rows = [{"kind": "combat", "name": "Зондирование", "technique_type": "special", "technique_subtype": "sensory"}]
        for text in self.renderers(rows):
            self.assertIn("Вид: Специальная вспомогательная (Сенсорика)", text)
            self.assertNotIn("Подтип:", text)

    def test_descriptions_uppercase_first_unicode_letter_without_rewriting_acronyms(self):
        description = "  «ёж использует НИН и API». Остальной РЕГИСТР сохранён."
        expected = "«Ёж использует НИН и API». Остальной РЕГИСТР сохранён."
        for kind in ("combat", "social"):
            rows = [{"kind": kind, "name": "Умение", "description": description}]
            original = deepcopy(rows)
            for text in self.renderers(rows, kind):
                self.assertIn(expected, text)
            self.assertEqual(rows, original)
        features = [{"name": "Дар", "feature_type": "injury", "description": description}]
        self.assertIn(expected, render_section("features", features))
        self.assertIn(expected, render_dossier_category("features", {"features": features}))

    def test_fitting_cards_move_whole_to_the_next_message_and_navigation_page(self):
        for kind in ("combat", "social"):
            rows = [
                {
                    "kind": kind,
                    "name": f"Карта {index}",
                    "description": f"Начало {index}. " + "Текст <>&🐱 " * 170 + f" Конец {index}.",
                }
                for index in (1, 2, 3)
            ]
            for text in self.renderers(rows, kind):
                parts = formatted_parts(text)
                self.assertGreater(len(parts), 1)
                self.assertEqual("".join(part["text"] for part in parts), text)
                for index in (1, 2, 3):
                    containing = [part["text"] for part in parts if f"Карта {index}" in part["text"]]
                    self.assertEqual(len(containing), 1)
                    self.assertIn(f"Конец {index}.", containing[0])
                for page in range(3):
                    body, navigation = dossier_page(text, context="Досье", page=page, callback="sw:page")
                    self.assertIn(f"Карта {page + 1}", body)
                    self.assertIn(f"Конец {page + 1}.", body)
                    self.assertLessEqual(utf16_length(body), 4096)

    async def test_nearly_maximum_card_remains_one_inline_edit(self):
        row = {"kind": "social", "name": "Большая карта", "description": "Правило. " + "Я" * 3980}
        text = render_dossier_category("social", {"techniques": [row]})
        page, _ = dossier_page(text, context="Досье", page=0, callback="sw:page")
        self.assertIn(row["description"], page)
        message = SimpleNamespace(answer=AsyncMock(), edit_text=AsyncMock())
        with editing_message(message):
            await send_text(message, page)
        message.edit_text.assert_awaited_once()
        message.answer.assert_not_awaited()

    def test_oversized_card_has_explicit_continuations_and_complete_safe_entities(self):
        description = "Правило <>&🐱.\n" * 700
        text = render_dossier_category(
            "combat", {"techniques": [{"kind": "combat", "name": "Огромная карта", "description": description}]}
        )
        parts = formatted_parts(text)
        self.assertGreater(len(parts), 1)
        self.assertTrue(any("Продолжение техники" in part["text"] for part in parts[1:]))
        reconstructed = "".join(
            part["text"].partition("\n")[2] if part["text"].startswith("Продолжение техники") else part["text"]
            for part in parts
        )
        self.assertEqual(reconstructed, text)
        for part in parts:
            size = utf16_length(part["text"])
            self.assertLessEqual(size, 4096)
            for entity in part["entities"]:
                self.assertLessEqual(entity.offset + entity.length, size)

    async def test_catalog_card_uses_complete_technique_presentation(self):
        description = "правило <>&🐱. " + "Полное продолжение. " * 30
        values = {"fields": {"name": "Удар", "description": description, "technique_type": "attack"}}
        state = SimpleNamespace(draft_id=1, revision=1, payload={})
        services = SimpleNamespace(
            catalog_admin=SimpleNamespace(describe_fields=AsyncMock(return_value=[])),
            conversations=SimpleNamespace(get=AsyncMock(return_value=None), set=AsyncMock(return_value=state)),
        )
        message = SimpleNamespace(answer=AsyncMock())
        await show_card(message, services, 1, {"kind": "combat", "values": values})
        rendered = "".join(call.args[0] for call in message.answer.await_args_list)
        self.assertIn("Правило <>&🐱. " + "Полное продолжение. " * 30, rendered)
        self.assertIn("Скорость: не указана", rendered)

    async def test_invalid_intermediate_catalog_fields_remain_visible_but_cannot_save(self):
        description = "правило для исправления. " + "Полное продолжение. " * 30
        values = {
            "fields": {"name": "Удар", "description": description, "technique_type": "support", "attack_speed": "fast"}
        }
        state = SimpleNamespace(draft_id=1, revision=1, payload={})
        services = SimpleNamespace(
            catalog_admin=SimpleNamespace(describe_fields=AsyncMock(return_value=[])),
            conversations=SimpleNamespace(get=AsyncMock(return_value=None), set=AsyncMock(return_value=state)),
        )
        message = SimpleNamespace(answer=AsyncMock())
        await show_card(message, services, 1, {"kind": "combat", "values": values})
        rendered = "".join(call.args[0] for call in message.answer.await_args_list)
        self.assertIn("Вид: Вспомогательная", rendered)
        self.assertIn("Правило для исправления. " + "Полное продолжение. " * 30, rendered)
        with self.assertRaises(ApplicationValidationError):
            normalize_definition("combat", values)

    def test_catalog_and_feature_input_normalizers_preserve_acronyms_when_uppercasing(self):
        expected = "«Ёж использует НИН и API»."
        for kind in ("combat", "social"):
            fields = {"name": "Умение", "description": "  «ёж использует НИН и API»."}
            result = normalize_definition(kind, {"fields": fields})
            self.assertEqual(result["fields"]["description"], expected)
        feature = FeatureHandler().normalize(
            {"action": "add", "name": "Дар", "feature_type": "injury", "description": "  «ёж использует НИН и API»."}
        )
        self.assertEqual(feature["description"], expected)


if __name__ == "__main__":
    unittest.main()
