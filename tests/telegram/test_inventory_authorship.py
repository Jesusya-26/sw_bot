"""Accepted equipment renders real identities and frozen historical skill values."""

import unittest
from copy import deepcopy

from sw_bot.interfaces.telegram.dossier_view import render_dossier_category
from sw_bot.interfaces.telegram.presentation import render_section


class InventoryAuthorshipTests(unittest.TestCase):
    def renderers(self, item):
        return render_dossier_category("equipment", {"inventory": [item]}), render_section("inventory", [item])

    def test_sealed_owner_and_sealer_use_links_and_saved_ninjutsu(self):
        item = {
            "name": "Большой свиток",
            "weight": 50,
            "quantity": 1,
            "location": "carried",
            "capacity": 500,
            "container_profile": {"storage_kind": "sealing", "allows_techniques": True},
            "sealed_technique": {
                "technique": {"name": "Присутствие Пустоты", "rank": "S"},
                "sealed_by_character_id": 4,
                "sealed_by_name": "Куби Номи",
                "sealed_by_ninjutsu": 3,
                "technique_owner_character_id": 4,
                "technique_owner_name": "Куби Номи",
                "technique_owner_ninjutsu": 3,
                "current_ninjutsu": 9,
                "sealed_by": "Старая подпись (Нин=8)",
                "technique_owner_label": "Другое имя (Нин=8)",
                "sealing_technique": {"name": "Запечатывание вспомогательных техник", "rank": "S"},
            },
        }
        original = deepcopy(item)
        for text in self.renderers(item):
            self.assertIn("Владелец техники: Куби Номи (Нин = 3)", text)
            self.assertIn("Автор запечатывания: Куби Номи (Нин = 3)", text)
            self.assertIn("Техника запечатывания: Запечатывание вспомогательных техник [S]", text)
            self.assertNotIn("Старая подпись", text)
            self.assertNotIn("Другое имя", text)
        self.assertEqual(item, original)

    def test_unlinked_craft_author_never_falls_back_to_legacy_name(self):
        item = {
            "name": "Кунай",
            "quantity": 1,
            "weight": 1,
            "modifications": [
                {
                    "name": "Волна",
                    "modification_type": "craft",
                    "author_character_id": None,
                    "author_name": None,
                    "author_ninjutsu": 4,
                    "author_label": "Бенико (Нин=4)",
                    "technique_owner_character_id": None,
                    "technique_owner_name": None,
                    "technique_owner_ninjutsu": 4,
                    "properties": {
                        "technique_owner_label": "Бенико (Нин=4)",
                        "source_notes": ["Автор: Бенико (Нин=4)"],
                    },
                }
            ],
        }
        for text in self.renderers(item):
            self.assertIn("Автор: ???", text)
            self.assertIn("Владелец техники: ???", text)
            self.assertNotIn("Бенико", text)

    def test_personal_technique_capacity_uses_paper_equivalent(self):
        for grade, capacity in (("sheet", 10), ("medium", 100), ("large", 500)):
            with self.subTest(grade=grade):
                item = {
                    "name": "Предмет",
                    "quantity": 1,
                    "weight": 1,
                    "sealing_profile": {"allows_techniques": True, "equivalent_paper_grade": grade},
                    "sealed_technique": {"technique": {"name": "Волна"}},
                }
                compact = self.renderers(item)[0]
                self.assertIn(f"Запечатано в «Предмет» — {capacity}/{capacity}:", compact)
                self.assertNotIn("техники 1/1", compact)

    def test_unstructured_preview_does_not_claim_an_unresolved_character_identity(self):
        item = {
            "name": "Кунай",
            "quantity": 1,
            "modifications": [{"name": "Волна", "modification_type": "craft", "author": "Бенико (Нин=4)"}],
        }
        for text in self.renderers(item):
            self.assertIn("Автор: ???", text)
            self.assertNotIn("Бенико", text)

    def test_poison_without_an_author_does_not_show_an_author_placeholder(self):
        for name in ("Сенбон с парализующим ядом", "Макибиши с парализующим ядом"):
            item = {
                "name": name,
                "quantity": 50,
                "weight": "0.1",
                "weapon_class": 1,
                "modifications": [
                    {
                        "name": "Яд",
                        "modification_type": "poison",
                        "author_character_id": None,
                        "author_name": None,
                        "author_label": None,
                        "author_ninjutsu": None,
                    }
                ],
            }
            for text in self.renderers(item):
                self.assertNotIn("Автор:", text)
                self.assertIn("КО: 1", text)
