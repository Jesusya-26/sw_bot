"""Accepted inventory uses catalog definitions and names distinct usage channels."""

import unittest
from copy import deepcopy

from sw_bot.interfaces.telegram import inventory_display
from sw_bot.interfaces.telegram.dossier_view import render_dossier_category
from sw_bot.interfaces.telegram.presentation import render_section
from sw_bot.interfaces.telegram.style import formatted_parts


class CanonicalInventoryDisplayTests(unittest.TestCase):
    def renderers(self, items):
        return render_dossier_category("equipment", {"inventory": items}), render_section("inventory", items)

    def test_catalog_definitions_win_over_legacy_instance_overrides(self):
        items = [
            {
                "name": "Кунай",
                "description": "Описание справочника",
                "weight": "2",
                "quantity": 3,
                "location": "carried",
                "custom_name": "Подмена имени",
                "custom_description": "Подмена описания",
                "unit_weight": "999",
                "weapon_class": 2,
            }
        ]
        original = deepcopy(items)
        compact, full = self.renderers(items)
        for text in (compact, full):
            self.assertIn("Кунай ×3", text)
            self.assertNotIn("Подмена", text)
            self.assertNotIn("999", text)
            self.assertIn("КО: 2", text)
        self.assertIn("Описание справочника", full)
        self.assertIn("(6)", compact)
        self.assertEqual(items, original)

    def test_each_container_heading_shows_load_and_capacity(self):
        items = [
            {
                "key": "bag",
                "name": "Рюкзак",
                "quantity": 1,
                "weight": 0,
                "location": "equipped",
                "is_container": True,
                "capacity": 30,
            },
            {"key": "item", "name": "Кунай", "quantity": 2, "weight": 3, "parent_key": "bag"},
            {
                "key": "empty",
                "name": "Большой рюкзак",
                "quantity": 1,
                "weight": 0,
                "location": "storage",
                "is_container": True,
                "capacity": 50,
            },
        ]
        for text in self.renderers(items):
            self.assertIn("Рюкзак ×1", text)
            self.assertIn("вес 6/30", text)
            self.assertIn("вес 0/50", text)

    def test_partial_unknown_load_and_soft_burden_are_explicit(self):
        items = [
            {"key": 1, "name": "Сумка", "quantity": 1, "weight": 0, "location": "carried", "capacity": 30},
            {"key": 2, "parent_key": 1, "name": "Груз", "quantity": 1, "weight": 10},
            {"key": 3, "parent_key": 1, "name": "Неизвестный груз", "quantity": 1, "weight": None},
        ]
        compact, full = self.renderers(items)
        for text in (compact, full):
            self.assertIn("вес ≥10/30, часть неизвестна", text)
            self.assertIn("С собой (0/100):", text)
            self.assertNotIn("Нагрузка с собой", text)
        for weight, consequence in (
            (100, ""),
            (101, "скорость вдвое ниже"),
            (200, "скорость вдвое ниже"),
            (201, "движение невозможно"),
        ):
            text = self.renderers([{"name": "Груз", "quantity": 1, "weight": weight, "location": "carried"}])[0]
            if consequence:
                self.assertIn(consequence, text)
            else:
                self.assertNotIn("скорость", text)
                self.assertNotIn("невозможно", text)

    def test_structured_owner_and_sealer_follow_technique_without_source_prose(self):
        items = [
            {
                "name": "Катана",
                "quantity": 1,
                "weight": 10,
                "custom_description": "Автор: Подмена\nСтарое описание",
                "sealed_technique": {
                    "technique": {"name": "Луч", "rank": "B"},
                    "technique_owner_label": "Владелец",
                    "sealed_by": "Печатник",
                    "sealed_by_character_id": 2,
                    "sealed_by_name": "Печатник",
                    "sealed_by_ninjutsu": 3,
                    "technique_owner_character_id": 1,
                    "technique_owner_name": "Владелец",
                    "technique_owner_ninjutsu": 4,
                },
            }
        ]
        for text in self.renderers(items):
            self.assertIn("Владелец техники: Владелец", text)
            self.assertLess(text.index("• Луч [B]"), text.index("Владелец техники: Владелец"))
            self.assertLess(text.index("• Луч [B]"), text.index("Автор запечатывания: Печатник"))
            self.assertEqual(text.count("Печатник"), 1)
            self.assertNotIn("Подмена", text)
            self.assertNotIn("Старое описание", text)

    def test_contents_headings_show_capacity_including_fully_sealed_techniques(self):
        items = [
            {
                "key": "scroll",
                "name": "Большой свиток",
                "weight": 50,
                "quantity": 1,
                "location": "carried",
                "capacity": 500,
                "container_profile": {"storage_kind": "sealing", "allows_techniques": True},
                "sealed_technique": {"technique": {"name": "Луч"}},
            },
            {"key": "bag", "name": "Рюкзак", "weight": 0, "quantity": 1, "location": "equipped", "capacity": 30},
            {"key": "cargo", "name": "Груз", "weight": 10, "quantity": 2, "parent_key": "bag"},
            {
                "key": "kunai",
                "name": "Кунай",
                "weight": 1,
                "quantity": 1,
                "location": "carried",
                "sealing_profile": {"capacity": 10, "allows_items": True},
            },
            {
                "key": "sealed",
                "name": "Печать",
                "weight": 1,
                "quantity": 6,
                "parent_key": "kunai",
                "placement_kind": "sealed",
            },
        ]
        compact, full = self.renderers(items)
        for text in (compact, full):
            self.assertIn("С собой (51/100):", text)
            self.assertNotIn("Нагрузка с собой", text)
        self.assertIn("запечатывание 500/500", full)
        self.assertIn("В «Рюкзак» — вес 20/30:", compact)
        self.assertIn("В «Кунай» — запечатывание 6/10:", compact)
        self.assertIn("Запечатано в «Большой свиток» — 500/500:", compact)
        self.assertNotIn("техники 1/1", compact)

    def test_identical_fifty_leaves_group_and_pages_remain_bounded(self):
        items = [
            {"inventory_item_id": index, "name": "Кунай", "quantity": 1, "weight": "0.1", "location": "carried"}
            for index in range(50)
        ]
        for text in self.renderers(items):
            self.assertEqual(text.count("• Кунай ×50"), 1)
            self.assertLess(len(text), 600)
            self.assertTrue(all(len(part["text"]) <= 4096 for part in formatted_parts(text)))

    def test_carried_heading_counts_roots_without_nested_or_equipped_weight(self):
        items = [
            {"key": "weapon", "name": "Снаряд", "quantity": 99, "weight": 1, "location": "carried"},
            {"key": "bag", "name": "Рюкзак", "quantity": 1, "weight": 0, "location": "carried", "capacity": 50},
            {"key": "cargo", "name": "Груз", "quantity": 5, "weight": 10, "parent_key": "bag"},
            {"key": "armor", "name": "Доспех", "quantity": 1, "weight": 100, "location": "equipped"},
        ]
        for text in self.renderers(items):
            self.assertEqual(text.count("С собой (99/100):"), 1)
            self.assertLess(text.index("С собой (99/100):"), text.index("• Снаряд ×99"))
            self.assertNotIn("Нагрузка с собой", text)
            self.assertNotIn("С собой:", text)

    def test_carried_heading_retains_an_incomplete_weight_lower_bound(self):
        items = [
            {"name": "Кунай", "quantity": 1, "weight": 1, "location": "carried"},
            {"name": "Неизвестный предмет", "quantity": 1, "weight": None, "location": "carried"},
        ]
        for text in self.renderers(items):
            self.assertIn("С собой (≥1/100, часть неизвестна):", text)
            self.assertNotIn("Нагрузка с собой", text)

    def test_browser_groups_keep_exact_ids_and_separate_state_and_placements(self):
        helper = getattr(inventory_display, "grouped_inventory_leaves", None)
        self.assertTrue(callable(helper), "A pure leaf-group helper must expose all concrete IDs")
        items = [
            {"inventory_item_id": 5, "name": "Кунай", "quantity": 1, "weight": 1, "location": "carried"},
            {"inventory_item_id": 3, "name": "Кунай", "quantity": 1, "weight": 1, "location": "carried"},
            {"inventory_item_id": 7, "name": "Кунай", "quantity": 1, "weight": 1, "location": "storage"},
            {
                "inventory_item_id": 8,
                "name": "Кунай",
                "quantity": 1,
                "weight": 1,
                "location": "carried",
                "durability": 80,
            },
        ]
        original = deepcopy(items)
        groups = helper(items)
        self.assertEqual([row["_instance_ids"] for row in groups], [[5, 3], [7], [8]])
        self.assertEqual(groups[0]["quantity"], 2)
        self.assertEqual(items, original)

    def test_canonical_combat_attributes_cannot_be_replaced_by_source_properties(self):
        items = [
            {
                "name": "Кунай",
                "quantity": 1,
                "weapon_class": 2,
                "modifications": [
                    {
                        "name": "Особая работа",
                        "modification_type": "custom",
                        "properties": {"weapon_class": 999, "source_notes": ["КО: 999"]},
                    }
                ],
            }
        ]
        text = self.renderers(items)[0]
        self.assertIn("КО: 2", text)
        self.assertNotIn("КО: 999", text)
