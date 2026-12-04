"""Dossier typography follows meaning rather than arbitrary line length."""

import unittest
from copy import deepcopy

from sw_bot.interfaces.telegram.dossier_view import render_dossier_category
from sw_bot.interfaces.telegram.style import formatted_parts


def bold_fragments(text):
    """Decode Telegram UTF-16 ranges to the literal strings seen by a reader."""
    result = []
    for part in formatted_parts(text):
        encoded = part["text"].encode("utf-16-le")
        result.extend(
            encoded[entity.offset * 2 : (entity.offset + entity.length) * 2].decode("utf-16-le")
            for entity in part["entities"]
            if entity.type == "bold"
        )
    return result


class DossierReadabilityTests(unittest.TestCase):
    def test_names_are_bold_but_item_counts_stats_and_descriptions_are_plain(self):
        text = (
            "Инвентарь\n\nС собой:\n"
            "• Катана из ЧП стали ×2 (20)\n  Автор: <Нори> & друзья\n\n"
            "• Волшебный фейерверк — особый предмет, освещает область радиусом 100м.\n"
            "• Чакра: 60\n"
            "На один предмет: не более одной печати."
        )
        fragments = bold_fragments(text)
        self.assertIn("Катана из ЧП стали", fragments)
        self.assertIn("Волшебный фейерверк", fragments)
        self.assertIn("Чакра:", fragments)
        self.assertNotIn("• Чакра: 60", fragments)
        self.assertFalse(any("особый предмет" in value or "100м" in value or "×2" in value for value in fragments))
        self.assertFalse(any("На один предмет" in value or "<Нори>" in value for value in fragments))
        self.assertEqual("".join(part["text"] for part in formatted_parts(text)), text)

    def test_feature_titles_have_stable_typography_for_short_and_long_descriptions(self):
        description = "Особый предмет.\nНа один предмет: одна печать. <Не HTML> & текст."
        text = render_dossier_category(
            "features", {"features": [{"name": "ВОЛШЕБНЫЙ ФЕЙЕРВЕРК", "description": description}]}
        )
        self.assertIn("• Волшебный Фейерверк\n" + description, text)
        fragments = bold_fragments(text)
        self.assertIn("Волшебный Фейерверк", fragments)
        self.assertFalse(any("Особый предмет" in value or "На один предмет" in value for value in fragments))

    def test_all_caps_names_are_normalized_only_for_display_and_acronyms_survive(self):
        sections = {
            "profile": {"name": "КУБИ НОМИ", "notes": "НИН×5 и ЧП СТАЛЬ остаются в исходном описании."},
            "inventory": [{"name": "КАТАНА из ЧП стали", "quantity": "1", "location": "carried"}],
        }
        original = deepcopy(sections)
        self.assertIn("Имя: Куби Номи", render_dossier_category("overview", sections))
        self.assertIn("НИН×5 и ЧП СТАЛЬ", render_dossier_category("overview", sections))
        self.assertIn("Катана из ЧП стали", render_dossier_category("equipment", sections))
        self.assertEqual(sections, original)

    def test_each_nested_container_is_separated_from_its_parent_and_following_sibling(self):
        text = render_dossier_category(
            "equipment",
            {
                "inventory": [
                    {"key": "bag", "name": "Рюкзак", "quantity": "1", "location": "carried"},
                    {"key": "scroll", "name": "Свиток", "quantity": "1", "parent_key": "bag"},
                    {"key": "blade", "name": "Кунай", "quantity": "1", "parent_key": "scroll"},
                    {"key": "next", "name": "Бинты", "quantity": "1", "location": "carried"},
                ]
            },
        )
        self.assertIn("Рюкзак ×1\n\nВ «Рюкзак» — вес ?/?, часть неизвестна:", text)
        self.assertIn("Свиток ×1\n\n  В «Свиток» — вес ?/?, часть неизвестна:", text)
        self.assertIn("Кунай ×1\n\n• Бинты", text)

    def test_poison_is_not_duplicated_when_source_item_already_names_its_variant(self):
        text = render_dossier_category(
            "equipment",
            {
                "inventory": [
                    {
                        "name": "Сенбон с парализующим ядом",
                        "quantity": "50",
                        "location": "carried",
                        "modifications": [
                            {
                                "name": "Яд",
                                "modification_type": "poison",
                                "description": "Сенбон с парализующим ядом",
                                "properties": {},
                            }
                        ],
                    },
                    {
                        "name": "Кунай",
                        "quantity": "1",
                        "location": "carried",
                        "modifications": [
                            {
                                "name": "Яд",
                                "modification_type": "poison",
                                "properties": {"poison_name": "Усыпляющий яд"},
                            }
                        ],
                    },
                    {
                        "name": "Сюрикен",
                        "quantity": "1",
                        "location": "carried",
                        "modifications": [{"name": "Яд", "modification_type": "poison", "properties": {}}],
                    },
                ]
            },
        )
        self.assertEqual(text.count("парализующим ядом"), 1)
        self.assertIn("↳ Усыпляющий яд", text)
        self.assertIn("↳ Яд: тип не указан", text)
        self.assertNotIn("↳ Яд\n", text)

    def test_combat_technique_has_distinct_lines_and_current_catalog_metadata(self):
        source_description = "Первое условие.\nПродолжение без потерь."
        text = render_dossier_category(
            "combat",
            {
                "techniques": [
                    {
                        "kind": "combat",
                        "name": "ВОЛНА",
                        "rank": "B",
                        "description": source_description,
                        "catalog_status": "found",
                        "catalog_entry": {
                            "name": "Волна",
                            "rank": "B",
                            "technique_type": "attack",
                            "description": "Описание справочника",
                            "chakra_control_required": "3",
                            "activation_chakra_cost": "12",
                            "maintenance_chakra_cost": "0",
                        },
                    }
                ]
            },
        )
        self.assertIn("• Волна [B]\nВид: Атакующая\nОписание: " + source_description, text)
        self.assertIn("Контроль чакры: не указано\nЗатраты чакры: активация — 10; поддержание — 0", text)
        self.assertIn("Справочник: найдена", text)
        self.assertIn("Волна [B]", bold_fragments(text))
        self.assertFalse(any("Первое условие" in value for value in bold_fragments(text)))

    def test_missing_and_ambiguous_techniques_do_not_appear_to_have_catalog_metadata(self):
        for state, warning in (("missing", "В справочнике не найдена"), ("ambiguous", "Найдено несколько вариантов")):
            text = render_dossier_category(
                "combat", {"techniques": [{"kind": "combat", "name": "Порыв", "catalog_status": state}]}
            )
            self.assertIn(warning, text)
            self.assertIn("Контроль чакры: не указано", text)
            self.assertNotIn("активация — 0", text)

    def test_recorded_classification_and_catalog_rank_are_used_without_guessing(self):
        text = render_dossier_category(
            "combat",
            {
                "techniques": [
                    {
                        "kind": "combat",
                        "name": "Печать",
                        "category": "Фуиндзюцу",
                        "catalog_status": "found",
                        "catalog_entry": {"rank": "C", "technique_type": "support", "description": "Точное правило."},
                    }
                ]
            },
        )
        self.assertIn("Печать [C]\nВид: Фуиндзюцу · Вспомогательная", text)
        self.assertIn("Описание: Точное правило.", text)

    def test_stats_are_grouped_without_losing_components_or_unknown_values(self):
        text = render_dossier_category(
            "stats",
            {
                "stats": [
                    {"code": "chakra", "base": "60", "bonus": "0", "temporary": "0"},
                    {"code": "ninjutsu", "base": "3"},
                    {"code": "yin_control", "base": "3", "bonus": "1", "temporary": "-2"},
                    {"name": "Неизвестное свойство", "base": None, "bonus": "1"},
                ]
            },
        )
        for heading in ("Таланты:", "Навыки:", "Контроль чакры:", "Другие характеристики:"):
            self.assertIn(heading, text)
        self.assertLess(text.index("Таланты:"), text.index("Навыки:"))
        self.assertLess(text.index("Навыки:"), text.index("Контроль чакры:"))
        self.assertIn("Инь: 3 (+1; временно −2) = 2", text)
        self.assertIn("Неизвестное свойство: не указано (+1)", text)
        self.assertNotIn("Неизвестное свойство: 0", text)
