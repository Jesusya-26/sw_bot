"""Player and moderator cards preserve instance distinctions and use readable values."""

import unittest
from copy import deepcopy
from decimal import Decimal

from sw_bot.interfaces.telegram.dossier_view import render_dossier_category
from sw_bot.interfaces.telegram.handlers.catalog_admin_ui import value_text
from sw_bot.interfaces.telegram.handlers.form_catalog_batches import entry_body
from sw_bot.interfaces.telegram.handlers.form_common import describe
from sw_bot.interfaces.telegram.presentation import render_section
from sw_bot.interfaces.telegram.review_editor import editor_entries


class PresentationConsistencyTests(unittest.TestCase):
    def test_reference_metadata_does_not_expose_internal_upkeep_override(self):
        rendered = describe({"name": "Перевоплощение", "maintenance_cost_override": 1})
        self.assertIn("Перевоплощение", rendered)
        self.assertNotIn("maintenance_cost_override", rendered)

    def render_inventory(self, items):
        return (
            render_section("inventory", items),
            render_dossier_category("equipment", {"inventory": items}),
        )

    def test_fifty_identical_units_share_one_display_row_without_mutating_instances(self):
        items = [{"inventory_item_id": 1, "name": "Сумка", "quantity": 1, "is_container": True}]
        for template, name in ((2, "Макибиши с ядом"), (3, "Сенбон с ядом")):
            for index in range(50):
                identifier = template * 100 + index
                items.append(
                    {
                        "inventory_item_id": identifier,
                        "item_template_id": template,
                        "parent_item_id": 1,
                        "name": name,
                        "quantity": Decimal("1"),
                        "weight": Decimal("0.01"),
                        "modifications": [
                            {
                                "item_modification_id": identifier,
                                "inventory_item_id": identifier,
                                "modification_type": "poison",
                                "name": "Яд",
                                "properties": {"poison_name": "Сонный яд", "source_notes": ["Нанесён мастером"]},
                                "created_at": f"2026-10-20T10:00:{index:02d}",
                            }
                        ],
                    }
                )
        original = deepcopy(items)
        for rendered in self.render_inventory(items):
            self.assertEqual(rendered.count("• Макибиши с ядом ×50"), 1)
            self.assertEqual(rendered.count("• Сенбон с ядом ×50"), 1)
            self.assertNotIn("• Макибиши с ядом ×1", rendered)
        self.assertIn("Макибиши с ядом ×50 (0.5)", self.render_inventory(items)[1])
        self.assertEqual(items, original)

    def test_distinct_instance_metadata_and_parent_containers_never_merge(self):
        base = {
            "item_template_id": 10,
            "name": "Кунай",
            "quantity": 1,
            "weight": "1",
            "location": "carried",
            "modifications": [{"name": "Яд", "properties": {"poison_name": "Сонный яд"}}],
        }
        variations = (
            {},
            {"modifications": [{"name": "Яд", "properties": {"poison_name": "Паралитический яд"}}]},
            {"weight": "2"},
            {"condition": "damaged"},
            {"durability": "80"},
            {"item_template_id": 11},
            {"location": "storage"},
            {"parent_item_id": 100, "location": None, "compartment_index": 1},
            {"parent_item_id": 100, "location": None, "compartment_index": 2},
            {"parent_item_id": 101, "location": None, "compartment_index": 1},
            {"sealed_technique": {"technique": {"name": "Искра", "rank": "C"}}},
            {"modifications": [{"name": "Яд", "properties": {"poison_name": "Сонный яд", "created_at": "now"}}]},
        )
        items = [dict(base, inventory_item_id=index + 1, **patch) for index, patch in enumerate(variations)]
        items.extend(
            {"inventory_item_id": identifier, "name": "Сумка", "quantity": 1, "is_container": True}
            for identifier in (100, 101)
        )
        for rendered in self.render_inventory(items):
            self.assertEqual(rendered.count("• Кунай ×1"), len(variations))
            self.assertEqual(rendered.count("• Сумка ×1"), 2)

    def test_acquisition_requests_do_not_split_equivalent_units_but_authors_and_payloads_do(self):
        base = {
            "item_template_id": 10,
            "name": "Сенбон с ядом",
            "quantity": 1,
            "weight": "0.1",
            "location": "carried",
            "modifications": [
                {
                    "modification_type": "poison",
                    "name": "Яд",
                    "author_character_id": 5,
                    "author": "Мастер",
                    "properties": {"poison_name": "Сонный яд", "technique": {"name": "Искра", "rank": "C"}},
                }
            ],
        }
        items = []
        for identifier in range(1, 5):
            item = deepcopy(base)
            item.update(inventory_item_id=identifier, source_request_id=100 + identifier)
            item["modifications"][0].update(item_modification_id=identifier, source_request_id=200 + identifier)
            items.append(item)
        items[2]["modifications"][0].update(author_character_id=6, author="Другой мастер")
        items[3]["modifications"][0]["properties"]["technique"]["name"] = "Волна"
        original = deepcopy(items)
        for rendered in self.render_inventory(items):
            self.assertEqual(rendered.count("• Сенбон с ядом ×2"), 1)
            self.assertEqual(rendered.count("• Сенбон с ядом ×1"), 2)
        self.assertEqual(items, original)

    def test_techniques_sort_by_rank_with_unknown_ranks_last_and_stable(self):
        rows = [
            {"kind": kind, "name": f"Техника {rank}", "rank": rank, "description": "Source description"}
            for kind in ("combat", "social")
            for rank in ("S", "B", "mystery", "D", "A", "E", "C", None)
        ]
        original = deepcopy(rows)
        expected = ["E", "D", "C", "B", "A", "S", "mystery", "None"]
        for category in ("combat", "social"):
            rendered = render_dossier_category(category, {"techniques": rows})
            offsets = [rendered.index(f"Техника {rank}") for rank in expected]
            self.assertEqual(offsets, sorted(offsets))
            self.assertIn("Source description", rendered)
        for data in (rows[:8], {"combat": rows[:8]}):
            rendered = render_section("techniques", data)
            offsets = [rendered.index(f"Техника {rank}") for rank in expected]
            self.assertEqual(offsets, sorted(offsets))
        self.assertEqual(rows, original)
        entries = editor_entries({"techniques": rows}, "combat", ["techniques.0.name: Проверьте название"])
        self.assertEqual(
            [entry.prefix for entry in entries], [f"techniques.{index}" for index in (5, 3, 6, 1, 4, 0, 2, 7)]
        )

    def test_known_material_and_property_codes_have_russian_labels(self):
        rendered = render_section(
            "inventory",
            [
                {
                    "key": "prosthesis",
                    "name": "Prototype ZX",
                    "quantity": 1,
                    "mount_host": {"material_code": "steel", "part_kind": "body"},
                    "modifications": [
                        {
                            "name": "Modification ZX",
                            "properties": {
                                "material_code": "steel",
                                "mount_scope": "limb",
                                "attack_speed": "fast",
                                "permanent": True,
                                "power_multiplier": "0.5",
                            },
                        }
                    ],
                }
            ],
        )
        self.assertIn("Материал: Сталь", rendered)
        self.assertIn("Место установки: Конечность", rendered)
        self.assertIn("Скорость атаки: Быстрая", rendered)
        self.assertIn("Постоянное действие: да", rendered)
        self.assertIn("Множитель силы: 0.5", rendered)
        self.assertIn("Prototype ZX", rendered)
        self.assertIn("Modification ZX", rendered)
        for code in ("steel", "material_code", "mount_scope", "attack_speed", "permanent", "power_multiplier"):
            self.assertNotIn(code, rendered)
        self.assertEqual(value_text("simple_chakra"), "Обычная чакра")
        self.assertEqual(value_text("Prototype ZX"), "Prototype ZX")

    def test_admin_preview_localizes_enums_in_context_and_retains_source_text(self):
        rendered = entry_body(
            {
                "name": "Prototype ZX",
                "operation": "update",
                "changes": [
                    {"path": "fields.attack_speed", "before": "medium", "after": "superfast"},
                    {"path": "fields.description", "before": None, "after": "support"},
                    {"path": "fields.material_code", "before": "wood", "after": "steel"},
                ],
            },
            {
                "fields.attack_speed": "Скорость атаки",
                "fields.description": "Описание",
                "fields.material_code": "Материал",
            },
        )
        self.assertIn("До: Средняя\nПосле: Супербыстрая", rendered)
        self.assertIn("До: Дерево\nПосле: Сталь", rendered)
        self.assertIn("Описание\nДо: не указано\nПосле: support", rendered)
        self.assertNotIn("medium", rendered)

    def test_technique_control_shows_only_its_name(self):
        technique = {
            "kind": "combat",
            "name": "Искра",
            "rank": "C",
            "chakra_control_name": "Контроль Катона",
            "chakra_control_required": 40,
        }
        for rendered in (
            render_section("techniques", [technique]),
            render_dossier_category("combat", {"techniques": [technique]}),
        ):
            self.assertIn("Контроль чакры: Катон", rendered)
            self.assertNotIn("40", rendered)


if __name__ == "__main__":
    unittest.main()
