"""Inventory techniques own their metadata below a shared compact heading."""

import unittest
from copy import deepcopy

from sw_bot.interfaces.telegram.dossier_view import render_dossier_category
from sw_bot.interfaces.telegram.presentation import render_section


class InventoryTechniqueMetadataTests(unittest.TestCase):
    def renderers(self, item, children=()):
        items = [item, *children]
        return (render_dossier_category("equipment", {"inventory": items}), render_section("inventory", items))

    def test_craft_metadata_follows_the_technique_after_item_stats(self):
        item = {
            "name": "Кунай с техникой «Пески [C]»",
            "quantity": 2,
            "weapon_class": 2,
            "custom_description": "Кунай с техникой «Пески [C]» ×2 (2)\nАвтор: Бенико\nКО: 2\nПодарок друга",
            "modifications": [
                {
                    "name": "Пески [C]",
                    "modification_type": "craft",
                    "author": "Бенико",
                    "author_character_id": 1,
                    "author_name": "Бенико",
                    "author_ninjutsu": 4,
                    "properties": {"source_notes": ["Автор: Бенико", "КО: 2"]},
                }
            ],
        }
        original = deepcopy(item)
        for text in self.renderers(item):
            self.assertIn("  • Пески [C] — ремесленная, постоянно, ½ силы", text)
            self.assertIn("    Автор: Бенико (Нин = 4)", text)
            self.assertLess(text.index("КО:"), text.index("• Пески"))
            self.assertLess(text.index("• Пески"), text.index("Автор: Бенико"))
            self.assertEqual(text.count("Автор: Бенико"), 1)
            self.assertNotIn("Подарок друга", text)
        self.assertEqual(item, original)

    def test_payload_owner_and_sealer_follow_the_payload_without_conflation(self):
        item = {
            "name": "Катана",
            "quantity": 1,
            "weapon_class": 4,
            "custom_description": "Владелец техники: Бенико\nАвтор запечатывания: Куби\nКО: 4",
            "modifications": [
                {
                    "name": "Луч [B]",
                    "modification_type": "seal",
                    "author": "Куби",
                    "author_character_id": 2,
                    "author_name": "Куби",
                    "author_ninjutsu": 3,
                    "properties": {"source_notes": ["Владелец техники: Бенико", "Автор запечатывания: Куби"]},
                }
            ],
            "sealed_technique": {
                "technique": {"name": "Луч", "rank": "B"},
                "sealed_by": "Куби",
                "sealed_by_character_id": 2,
                "sealed_by_name": "Куби",
                "sealed_by_ninjutsu": 3,
                "technique_owner_character_id": 1,
                "technique_owner_name": "Бенико",
                "technique_owner_ninjutsu": 4,
                "sealing_technique": {"name": "Запечатывание атак", "rank": "A"},
            },
        }
        for text in self.renderers(item):
            self.assertIn("  • Луч [B] — запечатанная, одно применение", text)
            self.assertLess(text.index("• Луч"), text.index("Владелец техники: Бенико"))
            self.assertLess(text.index("• Луч"), text.index("Автор запечатывания: Куби"))
            self.assertEqual(text.count("Владелец техники: Бенико"), 1)
            self.assertEqual(text.count("Автор запечатывания: Куби"), 1)
            self.assertIn("    Техника запечатывания: Запечатывание атак [A]", text)
            self.assertNotIn("Автор: Куби", text)

    def test_storage_operation_is_not_an_expendable_payload(self):
        item = {
            "key": "carrier",
            "name": "Кунай",
            "quantity": 1,
            "custom_description": "Владелец техники: Куби\nАвтор запечатывания: Куби",
            "modifications": [
                {
                    "name": "Запечатывание снаряжения [A]",
                    "modification_type": "seal",
                    "author": "Куби",
                    "author_character_id": 2,
                    "author_name": "Куби",
                    "author_ninjutsu": 3,
                    "technique_owner_character_id": 2,
                    "technique_owner_name": "Куби",
                    "technique_owner_ninjutsu": 3,
                    "properties": {"technique_owner_label": "Куби"},
                }
            ],
            "sealing_profile": {
                "allows_items": True,
                "sealing_technique": {"name": "Запечатывание снаряжения", "rank": "A"},
            },
        }
        child = {"key": "child", "name": "Печать", "quantity": 1, "parent_key": "carrier"}
        for text in self.renderers(item, [child]):
            self.assertIn("  • Запечатывание снаряжения [A] — создание хранилища", text)
            self.assertLess(text.index("• Запечатывание снаряжения"), text.index("Владелец техники: Куби"))
            self.assertLess(text.index("• Запечатывание снаряжения"), text.index("Автор запечатывания: Куби"))
            self.assertIn("• Печать ×1", text)
            self.assertNotIn("одно применение", text)
            self.assertEqual(text.count("Запечатывание снаряжения [A]"), 1)

    def test_legacy_custom_item_author_is_ignored_for_canonical_items(self):
        item = {
            "name": "Подарок",
            "quantity": 1,
            "custom_description": "Автор: Мастер оружия",
            "sealed_technique": {"technique": {"name": "Луч", "rank": "B"}, "sealed_by": "Куби"},
        }
        for text in self.renderers(item):
            self.assertNotIn("Автор: Мастер оружия", text)
            self.assertIn("Автор запечатывания: ???", text)
            self.assertNotIn("Владелец техники: Мастер оружия", text)

    def test_unknown_operation_or_author_is_not_invented(self):
        item = {"name": "Свиток", "quantity": 1, "sealed_technique": {"technique": {"name": "Туман", "rank": "S"}}}
        for text in self.renderers(item):
            self.assertIn("  • Туман [S] — запечатанная, одно применение", text)
            self.assertNotIn("Техника запечатывания:", text)
            self.assertNotIn("Автор:", text)
            self.assertIn("Автор запечатывания: ???", text)

    def test_distinct_craft_authors_are_attached_only_to_their_own_technique(self):
        item = {
            "name": "Посох",
            "quantity": 1,
            "modifications": [
                {
                    "name": "Луч",
                    "modification_type": "craft",
                    "author": "Первый",
                    "author_character_id": 3,
                    "author_name": "Первый",
                    "author_ninjutsu": 1,
                    "technique_owner_character_id": 3,
                    "technique_owner_name": "Первый",
                    "technique_owner_ninjutsu": 1,
                    "properties": {"source_notes": ["Владелец техники: Первый"]},
                },
                {
                    "name": "Туман",
                    "modification_type": "craft",
                    "author": "Второй",
                    "author_character_id": 4,
                    "author_name": "Второй",
                    "author_ninjutsu": 2,
                    "technique_owner_character_id": 4,
                    "technique_owner_name": "Второй",
                    "technique_owner_ninjutsu": 2,
                    "properties": {"source_notes": ["Владелец техники: Второй"]},
                },
            ],
        }
        for text in self.renderers(item):
            first, second = text.split("  • Туман", 1)
            self.assertIn("Владелец техники: Первый", first)
            self.assertNotIn("Владелец техники: Второй", first)
            self.assertIn("Владелец техники: Второй", second)
            self.assertNotIn("Владелец техники: Первый", second)

    def test_unrelated_seal_modification_keeps_its_own_author(self):
        item = {
            "name": "Катана",
            "quantity": 1,
            "sealed_technique": {
                "technique": {"name": "Луч", "rank": "B"},
                "sealed_by": "Куби",
                "sealed_by_character_id": 2,
                "sealed_by_name": "Куби",
                "sealed_by_ninjutsu": 3,
            },
            "modifications": [
                {
                    "name": "Взрывная печать",
                    "modification_type": "seal",
                    "author": "Ремесленник",
                    "author_character_id": 5,
                    "author_name": "Ремесленник",
                    "author_ninjutsu": 4,
                }
            ],
        }
        for text in self.renderers(item):
            self.assertIn("Взрывная печать", text)
            self.assertIn("Автор: Ремесленник", text)
            self.assertIn("Автор запечатывания: Куби", text)

    def test_recorded_profile_operation_remains_visible_for_a_payload(self):
        item = {
            "name": "Катана",
            "quantity": 1,
            "sealed_technique": {"technique": {"name": "Луч", "rank": "B"}},
            "sealing_profile": {
                "allows_techniques": True,
                "sealing_technique": {"name": "Запечатывание атак", "rank": "A"},
            },
        }
        for text in self.renderers(item):
            self.assertIn("    Техника запечатывания: Запечатывание атак [A]", text)
            self.assertNotIn("создание хранилища", text)
