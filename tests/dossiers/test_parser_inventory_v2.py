"""Structured equipment proposals from small, fictitious dossier fragments."""

import unittest

from sw_bot.modules.dossiers.contracts import DossierSnapshot, validate_snapshot
from sw_bot.modules.dossiers.parser import parse_dossier


class InventoryParserV2Tests(unittest.TestCase):
    def test_inventory_length_note_preserves_quantity_and_weight(self):
        snapshot = parse_dossier("ИМЯ: Тест\nИнвентарь\nС собой:\n• Леска ×2 (6) (10 метров)").candidates[0]
        (item,) = snapshot.inventory
        self.assertEqual(item["name"], "Леска")
        self.assertEqual(item["quantity"], "2")
        self.assertEqual(item["unit_weight"], "3")
        self.assertEqual(item["description"], "Леска ×2 (6) (10 метров)")

    def test_prosthesis_slots_and_launcher_capacity_are_distinct(self):
        snapshot = parse_dossier(
            """ИМЯ: Тест
Инвентарь
Надето:
• Усиленный протез ×1 (10)
Усиленный протез (2 слота):
• Пусковой механизм (1 слот)
• Телескопический механизм (1 слот)
В пусковом механизме (8/10):
• Сенбон ×50 (5)
"""
        ).candidates[0]
        self.assertEqual(snapshot.schema_version, 2)
        host, launcher, telescope, ammo = snapshot.inventory
        self.assertEqual(host["mount_host"], {"slot_capacity": 2, "part_kind": "limb", "material_code": None})
        self.assertIsNone(host["capacity"])
        self.assertIsNot(host["is_container"], True)
        self.assertEqual(launcher["placement_kind"], "mounted")
        self.assertEqual(telescope["placement_kind"], "mounted")
        self.assertEqual(ammo["placement_kind"], "stored")
        self.assertEqual(launcher["capacity"], "10")
        self.assertIsNone(launcher["mount_host"])

    def test_equipment_operation_creates_unresolved_personal_proposal(self):
        snapshot = parse_dossier(
            """ИМЯ: Тест
Инвентарь
С собой:
• Дротик с запечатанной техникой «Запечатывание снаряжения [A]» ×1
В дротике (6/10):
• Печать ×6
Особенности
• Предметные печати — подтверждение требует администратора.
"""
        ).candidates[0]
        carrier, cargo = snapshot.inventory
        self.assertEqual(snapshot.schema_version, 2)
        self.assertEqual(carrier["catalog_name"], "Дротик")
        self.assertIsNot(carrier["is_container"], True)
        self.assertIsNone(carrier["capacity"])
        self.assertEqual(carrier["sealing_profile"]["capacity"], "10")
        self.assertEqual(carrier["sealing_profile"]["sealing_technique"]["rank"], "A")
        self.assertEqual(carrier["sealing_profile"]["allowed_character"], "self")
        self.assertEqual(carrier["sealing_profile"]["compartment_count"], 1)
        self.assertFalse(carrier["sealing_profile"]["allows_techniques"])
        self.assertIsNone(carrier["sealed_technique"])
        self.assertEqual(cargo["placement_kind"], "sealed")
        self.assertEqual(snapshot.features[0]["key"], "feature-1")
        self.assertIsNone(carrier["sealing_profile"]["source_feature_key"])
        self.assertTrue(any(issue.path.endswith("source_feature_key") for issue in validate_snapshot(snapshot, True)))

    def test_payload_row_is_not_an_inventory_or_learned_technique(self):
        snapshot = parse_dossier(
            """ИМЯ: Тест
Инвентарь
С собой:
• Большой свиток ×1
В большом свитке (500/500):
• Техника «Туман [S]» ×1 (500)
Автор: Автор
"""
        ).candidates[0]
        self.assertEqual(snapshot.schema_version, 2)
        self.assertEqual(len(snapshot.inventory), 1)
        carrier = snapshot.inventory[0]
        self.assertEqual(carrier["sealed_technique"]["technique"]["name"], "Туман")
        self.assertEqual(carrier["sealed_technique"]["technique"]["rank"], "S")
        self.assertEqual(carrier["sealed_technique"]["sealed_by"], "Автор")
        self.assertIn("Техника «Туман [S]» ×1 (500)", carrier["description"])
        self.assertEqual(snapshot.techniques, ())

    def test_payload_with_unknown_carrier_or_invalid_quantity_never_creates_phantom_equipment(self):
        for prefix, quantity in (("", "1"), ("• Большой свиток ×1\nВ большом свитке (500/500):\n", "2")):
            with self.subTest(prefix=prefix, quantity=quantity):
                result = parse_dossier(f"ИМЯ: Тест\nИнвентарь\nС собой:\n{prefix}• Техника «Туман [S]» ×{quantity}")
                self.assertFalse(any(item["name"].startswith("Техника «") for item in result.candidates[0].inventory))
                self.assertTrue(any(issue.code == "invalid_filling" and issue.blocking for issue in result.issues))
                self.assertIn("Техника «Туман [S]»", "\n".join(result.candidates[0].unrecognized_blocks))

    def test_payload_modification_keeps_display_and_base_names(self):
        snapshot = parse_dossier(
            """ИМЯ: Тест
Инвентарь
С собой:
• Катана с запечатанной техникой «Вспышка [B]» ×1
Автор запечатывания: Автор
"""
        ).candidates[0]
        item = snapshot.inventory[0]
        self.assertEqual(item["catalog_name"], "Катана")
        self.assertIn("Вспышка", item["name"])
        self.assertEqual(item["sealed_technique"]["technique"]["name"], "Вспышка")
        self.assertEqual(item["sealed_technique"]["sealed_by"], "Автор")
        self.assertIsNotNone(item["sealing_profile"])
        self.assertEqual(item["sealing_profile"]["max_technique_rank"], "B")
        self.assertFalse(item["sealing_profile"]["allows_items"])
        self.assertFalse(any(issue.path.endswith(".capacity") for issue in validate_snapshot(snapshot, True)))

    def test_multiple_explicit_seals_remain_ambiguous_without_selecting_a_payload(self):
        for first in ("Первая [C]", "Запечатывание снаряжения [A]"):
            with self.subTest(first=first):
                line = f"Дротик с запечатанной техникой «{first}» и запечатанной техникой «Вторая [B]» ×1"
                result = parse_dossier(f"ИМЯ: Тест\nИнвентарь\nС собой:\n• {line}")
                item = result.candidates[0].inventory[0]
                self.assertIsNone(item["sealed_technique"]["technique"])
                self.assertIsNone(item["sealing_profile"])
                self.assertEqual(len(item["modifications"]), 2)
                self.assertEqual(item["description"], line)
                self.assertTrue(any(issue.code == "ambiguous_item_seals" and issue.blocking for issue in result.issues))
                restored = DossierSnapshot.from_dict(result.candidates[0].to_dict())
                self.assertIn(
                    ("required_field", "inventory.0.sealed_technique.technique"),
                    {(issue.code, issue.path) for issue in validate_snapshot(restored, for_approval=True)},
                )

    def test_plain_inventory_remains_version_one(self):
        snapshot = parse_dossier("ИМЯ: Тест\nИнвентарь\nС собой:\n• Дротик ×1").candidates[0]
        self.assertEqual(snapshot.schema_version, 1)
        self.assertNotIn("catalog_name", snapshot.inventory[0])

    def test_explicit_total_mass_becomes_exact_instance_mass(self):
        snapshot = parse_dossier(
            """ИМЯ: Тест
Инвентарь
С собой:
• Дротик ×2 (4)
• Обычный дротик ×10 (10)
• Бинт ×5 (1)
• Неизвестный предмет ×1
• Механизм (2 слота)
"""
        ).candidates[0]
        self.assertEqual(snapshot.schema_version, 2)
        self.assertEqual([item["unit_weight"] for item in snapshot.inventory], ["2", "1", "0.2", None, None])
        self.assertTrue(all(item["weight"] is None for item in snapshot.inventory))

    def test_unrepresentable_source_mass_is_reviewable_without_rounding(self):
        result = parse_dossier("ИМЯ: Тест\nИнвентарь\nС собой:\n• Бинт ×3 (1)")
        self.assertIsNone(result.candidates[0].inventory[0].get("unit_weight"))
        self.assertTrue(any(issue.code == "unrepresentable_unit_weight" and issue.blocking for issue in result.issues))

    def test_v2_keeps_intrinsic_scroll_contents_sealed_and_ordinary_bag_contents_stored(self):
        snapshot = parse_dossier(
            """ИМЯ: Тест
Инвентарь
С собой:
• Большой свиток ×1
В большом свитке (1/500):
• Печать ×1
С собой:
• Протез ×1
Протез (1 слот):
• Механизм (1 слот)
С собой:
• Рюкзак ×1
В рюкзаке (1/30):
• Дротик с техникой «Вспышка [C]» ×1
"""
        ).candidates[0]
        scroll, seal, _, _, _, dart = snapshot.inventory
        self.assertEqual(snapshot.schema_version, 2)
        self.assertEqual(seal["placement_kind"], "sealed")
        self.assertEqual(seal["parent_key"], scroll["key"])
        self.assertEqual(dart["placement_kind"], "stored")
        self.assertEqual(dart["catalog_name"], "Дротик")

    def test_puppet_slot_heading_does_not_create_a_prosthesis_host(self):
        snapshot = parse_dossier(
            "ИМЯ: Тест\nИнвентарь\nС собой:\n• Марионетка ×1\nМарионетка (2 слота):\n• Механизм (1 слот)"
        ).candidates[0]
        self.assertNotIn("mount_host", snapshot.inventory[0])

    def test_arbitrary_named_scroll_is_not_assumed_to_have_sealing_storage(self):
        snapshot = parse_dossier(
            """ИМЯ: Тест
Инвентарь
С собой:
• Дротик с запечатанной техникой «Вспышка [C]» ×1
• Свиток контракта ×1
В свитке контракта (1/10):
• Дротик ×1
"""
        ).candidates[0]
        self.assertEqual(snapshot.inventory[-1]["placement_kind"], "stored")
