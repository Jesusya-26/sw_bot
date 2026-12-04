"""Styled messages keep user text literal and Telegram entity ranges valid."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from sw_bot.interfaces.telegram.dossier_view import render_dossier_category
from sw_bot.interfaces.telegram.style import card, formatted_parts
from sw_bot.interfaces.telegram.text import send_text


def utf16_length(text):
    return len(text.encode("utf-16-le")) // 2


class TextStyleTests(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def bold_texts(text):
        return [
            part["text"]
            .encode("utf-16-le")[entity.offset * 2 : (entity.offset + entity.length) * 2]
            .decode("utf-16-le")
            for part in formatted_parts(text)
            for entity in part["entities"]
            if entity.type == "bold"
        ]

    def test_technique_name_with_punctuation_is_bold_without_bolding_description(self):
        text = render_dossier_category(
            "combat",
            {
                "techniques": {
                    "combat": [
                        {"name": "Призыв: Мыши. Малый", "rank": "D", "description": "Призывает мышей."},
                    ]
                }
            },
        )
        bold = self.bold_texts(text)
        self.assertIn("Призыв: Мыши. Малый [D]", bold)
        self.assertNotIn("Призывает мышей.", bold)

    def test_stats_only_emphasize_names_without_equipment_or_group_headings(self):
        text = render_dossier_category(
            "stats",
            {
                "stats": [
                    {
                        "code": "agility",
                        "name": "Ловкость",
                        "base_value": 60,
                        "bonus_value": 0,
                        "temporary_value": -5,
                        "equipment_sources": [{"name": "Тяжёлый доспех", "value": -5}],
                    },
                    {"code": "ninjutsu", "name": "Ниндзюцу", "base_value": 3},
                ]
            },
        )
        bold = self.bold_texts(text)
        self.assertIn("Ловкость:", bold)
        self.assertIn("Ниндзюцу:", bold)
        self.assertNotIn("Таланты:", bold)
        self.assertNotIn("Навыки:", bold)
        self.assertFalse(any("Тяжёлый доспех" in value for value in bold))

    def test_card_formats_literal_content_without_interpreting_markup(self):
        text = card("Персонаж <b>не HTML</b>", "Имя: <Тест> & друзья\nОписание: **буквально**", icon="👤")
        (part,) = formatted_parts(text)

        self.assertEqual(part["text"], text)
        self.assertIsNone(part["parse_mode"])
        self.assertTrue(part["entities"])
        self.assertTrue(all(entity.type == "bold" for entity in part["entities"]))
        title = part["entities"][0]
        self.assertEqual(title.offset, 0)
        self.assertEqual(title.length, utf16_length(text.splitlines()[0]))

    def test_long_unicode_parts_preserve_every_character_and_valid_entity_offsets(self):
        text = card("Техники", "Имя: <Кот🐱> & печать\n" + "🌙 длинное описание <>&\n" * 180, icon="📚")
        parts = formatted_parts(text, limit=170)

        self.assertGreater(len(parts), 1)
        self.assertEqual("".join(part["text"] for part in parts), text)
        for part in parts:
            size = utf16_length(part["text"])
            self.assertLessEqual(size, 170)
            for entity in part["entities"]:
                self.assertGreater(entity.length, 0)
                self.assertGreaterEqual(entity.offset, 0)
                self.assertLessEqual(entity.offset + entity.length, size)

    async def test_sender_preserves_content_and_attaches_controls_to_final_part(self):
        text = card("Досье", "Имя: <Тест>\n" + "🔥" * 2200, icon="📋")
        keyboard = object()
        message = SimpleNamespace(answer=AsyncMock())

        await send_text(message, text, keyboard)

        calls = message.answer.await_args_list
        self.assertGreater(len(calls), 1)
        self.assertEqual("".join(call.args[0] for call in calls), text)
        self.assertTrue(calls[0].kwargs["entities"])
        self.assertTrue(all(call.kwargs["parse_mode"] is None for call in calls))
        self.assertTrue(all(call.kwargs["reply_markup"] is None for call in calls[:-1]))
        self.assertIs(calls[-1].kwargs["reply_markup"], keyboard)


if __name__ == "__main__":
    unittest.main()
