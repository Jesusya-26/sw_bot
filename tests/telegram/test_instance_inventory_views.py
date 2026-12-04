"""Inventory cards keep physical storage, personal seals, and mounts distinct."""

import unittest

from sw_bot.interfaces.telegram.presentation import render_import, render_section


class InstanceInventoryPresentationTests(unittest.TestCase):
    def test_saved_instance_details_do_not_hide_weight_or_modification_properties(self):
        rendered = render_section(
            "inventory",
            [
                {
                    "key": "kunai",
                    "name": "Кунай",
                    "quantity": "2",
                    "weight": "2",
                    "unit_weight": "999",
                    "price_ryo": 60,
                    "sealed_technique": {
                        "technique": {"name": "Вспышка", "rank": "C", "description": "Важное описание"}
                    },
                    "modifications": [
                        {"name": "Механизм", "modification_type": "custom", "properties": {"slot_capacity": 2}}
                    ],
                }
            ],
        )
        self.assertIn("Вес единицы: 2", rendered)
        self.assertIn("Цена, рё: 60", rendered)
        self.assertIn("Важное описание", rendered)
        self.assertIn("Вместимость установки, слотов: 2", rendered)

    def test_personal_seal_has_provenance_and_does_not_replace_catalog_capacity(self):
        rendered = render_section(
            "inventory",
            [
                {
                    "key": "carrier",
                    "name": "Личная сумка",
                    "catalog_name": "Сумка",
                    "quantity": "1",
                    "capacity": "30",
                    "capacity_unit": "weight",
                    "sealing_profile": {
                        "source_feature_name": "Особый талант",
                        "allowed_character_name": "Герой",
                        "carrier_size_class": "small",
                        "capacity": "10",
                        "capacity_mode": "bounded",
                        "max_technique_rank": "C",
                        "equivalent_paper_grade": "sheet",
                        "sealing_technique": {"name": "Запечатывание снаряжения", "rank": "A"},
                    },
                }
            ],
        )
        for text in (
            "Шаблон: Сумка",
            "Физическая вместимость: 30",
            "Личное запечатывание",
            "Вместимость: 10",
            "Основание: Особый талант",
            "Пользователь: Герой",
            "Размер носителя: Маленький",
            "Предел техники: C",
            "Запечатывание снаряжения [A]",
        ):
            self.assertIn(text, rendered)
        self.assertNotIn("source_feature_id", rendered)

    def test_mount_slots_and_placement_are_visible_without_inventing_weight(self):
        rendered = render_section(
            "inventory",
            [
                {
                    "key": "prosthesis",
                    "name": "Протез",
                    "quantity": "1",
                    "weight": "10",
                    "mount_host": {"slot_capacity": 2, "slots_used": 1},
                },
                {
                    "key": "launcher",
                    "name": "Пусковой механизм",
                    "quantity": "1",
                    "parent_key": "prosthesis",
                    "placement_kind": "mounted",
                    "installation": {"slot_cost": 1},
                    "capacity": "10",
                    "capacity_unit": "projectile",
                },
                {
                    "key": "ammo",
                    "name": "Снаряд",
                    "quantity": "1",
                    "parent_key": "launcher",
                    "placement_kind": "stored",
                    "compartment_index": 1,
                },
            ],
        )
        for text in (
            "Места для механизмов: 1/2",
            "Установлено",
            "Стоимость установки: 1",
            "боеприпасов",
            "Хранится внутри",
            "Отсек: 1",
        ):
            self.assertIn(text, rendered)
        self.assertIn("боеприпасы ?/10, часть неизвестна", rendered)
        self.assertNotIn("Вес единицы: 100", rendered)

    def test_sealed_payload_is_shown_under_its_carrier(self):
        rendered = render_section(
            "inventory",
            [
                {
                    "key": "kunai",
                    "name": "Кунай",
                    "quantity": "1",
                    "sealed_technique": {
                        "technique": {"name": "Вспышка", "rank": "C", "technique_type": "attack"},
                        "sealing_technique": {"name": "Запечатывание атаки", "rank": "B"},
                        "sealed_by": "Герой",
                    },
                },
                {"key": "paper", "name": "Лист", "quantity": "1", "parent_key": "kunai", "placement_kind": "sealed"},
            ],
        )
        self.assertIn("• Кунай ×1", rendered)
        self.assertIn("техники 1/1\n  • Вспышка [C] — запечатанная", rendered)
        self.assertIn("Автор запечатывания: ???", rendered)
        self.assertIn("Запечатано", rendered)
        self.assertNotIn("Изучена", rendered)

    def test_import_overview_does_not_replace_dossier_values_with_collection_counts(self):
        rendered = render_import(
            {
                "inventory": [
                    {"sealing_profile": {}, "mount_host": {}, "sealed_technique": {"technique": {"name": "Вспышка"}}}
                ],
                "techniques": [{"kind": "combat", "name": "Другая техника"}],
            },
            (),
        )
        self.assertNotIn("Техники: боевые — 1", rendered)
        self.assertNotIn("Личное запечатывание: 1", rendered)
        self.assertNotIn("Места установки: 1", rendered)
        self.assertNotIn("Запечатанные техники: 1", rendered)


if __name__ == "__main__":
    unittest.main()
