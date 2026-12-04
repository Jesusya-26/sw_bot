"""Inventory titles and embedded techniques keep their separate meanings."""

import unittest
from copy import deepcopy

from sw_bot.interfaces.telegram.dossier_view import render_dossier_category
from sw_bot.interfaces.telegram.presentation import render_section
from sw_bot.modules.dossiers.parser import parse_dossier


class InventoryTechniqueContentsTests(unittest.TestCase):
    def test_prepared_seal_is_visible_in_both_preview_and_accepted_inventory(self):
        items = [
            {
                "name": "Танто",
                "quantity": 1,
                "sealed_technique": {
                    "is_artisan_prepared": True,
                    "technique": {"name": "Клык ветра", "rank": "B"},
                    "sealing_technique": {"name": "Запечатывание атакующих техник", "rank": "B"},
                },
            }
        ]
        for rendered in self.render_inventory(items):
            self.assertIn("Готовая печать ремесленника", rendered)
            self.assertIn("одно применение", rendered)
            self.assertIn("Запечатывание атакующих техник", rendered)

    def render_inventory(self, items):
        return (
            render_dossier_category("equipment", {"inventory": items}),
            render_section("inventory", items),
        )

    def test_sealed_payload_and_craft_render_beneath_plain_item_titles(self):
        items = [
            {
                "key": "blade",
                "name": "Катана из ЧП стали с запечатанной техникой «Луч [B]»",
                "quantity": 1,
                "unit_weight": 10,
                "sealed_technique": {
                    "technique": {"name": "Луч", "rank": "B"},
                    "sealed_by": "Мастер",
                    "sealed_by_character_id": 1,
                    "sealed_by_name": "Мастер",
                    "sealed_by_ninjutsu": 4,
                },
                "modifications": [{"modification_type": "seal", "name": "Луч [B]"}],
            },
            {
                "key": "dart",
                "name": "Аэродинамический кунай с техникой «Пески [C]»",
                "quantity": 1,
                "modifications": [
                    {
                        "modification_type": "technique",
                        "name": "Пески [C]",
                        "author": "Кузнец",
                        "author_character_id": 2,
                        "author_name": "Кузнец",
                        "author_ninjutsu": 3,
                    }
                ],
            },
        ]
        original = deepcopy(items)
        for rendered in self.render_inventory(items):
            self.assertIn("• Катана из ЧП стали ×1", rendered)
            self.assertIn("  • Луч [B] — запечатанная", rendered)
            self.assertIn("Луч [B]", rendered)
            self.assertIn("• Аэродинамический кунай ×1", rendered)
            self.assertIn("  • Пески [C] — ремесленная", rendered)
            self.assertIn("Пески [C]", rendered)
            self.assertIn("Мастер", rendered)
            self.assertIn("Кузнец", rendered)
            self.assertNotIn("стали с запечатанной техникой", rendered)
            self.assertNotIn("кунай с техникой", rendered)
        self.assertEqual(items, original)

    def test_equipment_seal_displays_operation_and_actual_nested_items(self):
        snapshot = parse_dossier(
            "ИМЯ: Тест\nИнвентарь\nС собой:\n"
            "• Дротик с запечатанной техникой «Запечатывание снаряжения [A]» ×1\n"
            "В дротике (1/10):\n• Печать ×1"
        ).candidates[0]
        for rendered in self.render_inventory(snapshot.inventory):
            self.assertIn("• Дротик ×1", rendered)
            self.assertIn("  • Запечатывание снаряжения [A] — создание хранилища", rendered)
            self.assertIn("• Печать ×1", rendered)
            self.assertNotIn("Запечатанная техника: Запечатывание снаряжения", rendered)

    def test_scroll_payload_is_named_contents_without_a_physical_payload_weight(self):
        snapshot = parse_dossier(
            "ИМЯ: Тест\nИнвентарь\nС собой:\n• Большой свиток ×1 (50)\n"
            "В большом свитке (500/500):\n• Техника «Туман [S]» ×1 (500)\nАвтор: Нори"
        ).candidates[0]
        for rendered in self.render_inventory(snapshot.inventory):
            self.assertIn("  • Туман [S] — запечатанная", rendered)
            self.assertIn("Туман [S]", rendered)
            self.assertNotIn("Нори", rendered)
            self.assertEqual(rendered.count("Автор запечатывания: ???"), 1)
            self.assertNotIn("Техника «Туман [S]» ×1 (500)", rendered)
            self.assertNotIn("Вес единицы: 500", rendered)

    def test_canonical_material_rename_drops_only_redundant_source_heading(self):
        source_heading = "Усовершенствованный протез из ЧП металла ×1 (10)"
        items = [
            {
                "key": "host",
                "name": "Усовершенствованный протез из ЧП стали",
                "quantity": 1,
                "description": source_heading + "\nАвтор: Нори",
                "modifications": [
                    {
                        "name": "Улучшение",
                        "modification_type": "custom",
                        "author": "Нори",
                        "author_character_id": 3,
                        "author_name": "Нори",
                        "author_ninjutsu": 4,
                        "properties": {"source_notes": [source_heading, "Автор: Нори", "Метка ×1 (10) сохранена"]},
                    }
                ],
            },
            {"key": "mechanism", "name": "Механизм", "quantity": 1, "parent_key": "host", "placement_kind": "mounted"},
        ]
        for rendered in self.render_inventory(items):
            self.assertIn("• Усовершенствованный протез из ЧП стали ×1", rendered)
            self.assertNotIn(source_heading, rendered)
            self.assertIn("Автор: Нори", rendered)
            self.assertNotIn("Метка ×1 (10) сохранена", rendered)
            self.assertIn("• Механизм ×1", rendered)

    def test_unrecognized_catalog_name_suffix_survives_but_instance_prose_is_ignored(self):
        items = [{"name": "Меч с историей «Туман»", "quantity": 1, "custom_description": "Подарок от мастера"}]
        for rendered in self.render_inventory(items):
            self.assertIn("Меч с историей «Туман» ×1", rendered)
            self.assertNotIn("Подарок от мастера", rendered)

    def test_latin_preposition_and_multiple_known_clauses_keep_only_the_base_title(self):
        items = [
            {
                "name": "Катана из ЧП стали c запечатанной техникой «Луч [B]»",
                "quantity": 1,
                "sealed_technique": {"technique": {"name": "Луч", "rank": "B"}},
            },
            {
                "name": "Доспех с ремесленной техникой «Саван [B]» и запечатанной техникой «Копьё [A]»",
                "quantity": 1,
                "modifications": [{"modification_type": "craft", "name": "Саван [B]"}],
                "sealed_technique": {"technique": {"name": "Копьё", "rank": "A"}},
            },
        ]
        for rendered in self.render_inventory(items):
            self.assertIn("• Катана из ЧП стали ×1", rendered)
            self.assertIn("• Доспех ×1", rendered)
            self.assertIn("Саван [B]", rendered)
            self.assertIn("Копьё [A]", rendered)
            self.assertNotIn("стали c запечатанной", rendered)

    def test_bare_technique_clause_imports_as_permanent_craft(self):
        snapshot = parse_dossier("ИМЯ: Тест\nИнвентарь\nС собой:\n• Кунай с техникой «Пески [C]» ×1").candidates[0]
        modification = snapshot.inventory[0]["modifications"][0]
        self.assertEqual(modification["modification_type"], "craft")
        self.assertIs(modification["properties"].get("permanent"), True)
        self.assertEqual(modification["properties"].get("power_multiplier"), "0.5")
        self.assertFalse(snapshot.inventory[0].get("sealed_technique"))

    def test_structured_seal_does_not_infer_craft_from_an_old_source_title(self):
        items = [
            {
                "name": "Доспех с ремесленной техникой «Саван [B]» и запечатанной техникой «Копьё [A]»",
                "quantity": 1,
                "sealed_technique": {"technique": {"name": "Копьё", "rank": "A"}},
                "modifications": [{"modification_type": "seal", "name": "Копьё [A]"}],
            }
        ]
        for rendered in self.render_inventory(items):
            self.assertIn("• Доспех ×1", rendered)
            self.assertIn("Копьё [A]", rendered)
            self.assertNotIn("Саван", rendered)
            self.assertNotIn("Ремесленная техника", rendered)

    def test_parsed_craft_and_sealed_payload_raise_the_existing_conflict(self):
        result = parse_dossier(
            "ИМЯ: Тест\nИнвентарь\nС собой:\n" "• Доспех с техникой «Саван [B]» и запечатанной техникой «Копьё [A]» ×1"
        )
        self.assertTrue(
            any(issue.code == "craft_sealed_technique_conflict" and issue.blocking for issue in result.issues)
        )
        self.assertEqual(len(result.candidates[0].inventory[0]["modifications"]), 2)
