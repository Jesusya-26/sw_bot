"""Equipment checks use catalog facts rather than instance names or body-slot text."""

import unittest

from sw_bot.modules.inventory.equipment import equipment_issues, equipment_rule


def worn(item_id, template_id, **changes):
    return {
        "inventory_item_id": item_id,
        "item_template_id": template_id,
        "character_id": 4,
        "name": "Предмет",
        "parent_item_id": None,
        "location": "equipped",
        "quantity": 1,
        **changes,
    }


class EquipmentTests(unittest.TestCase):
    def test_variants_share_the_base_group_even_with_different_instance_slots(self):
        templates = {1: {"is_wearable": True, "equipment_group": "helmet"}, 2: {"base_template_id": 1}}
        issues = equipment_issues([worn(1, 1, equipment_slot="голова"), worn(2, 2, equipment_slot="другой")], templates)
        self.assertEqual(len(issues), 1)
        self.assertIn("шлем", issues[0][1].lower())

    def test_stored_carried_nested_and_retired_items_do_not_occupy_a_group(self):
        templates = {1: {"is_wearable": True, "equipment_group": "backpack"}}
        items = [
            worn(1, 1),
            worn(2, 1, location="storage"),
            worn(3, 1, location="carried"),
            worn(4, 1, parent_item_id=1, location=None),
            worn(5, 1, retired_at="yesterday"),
        ]
        self.assertEqual(equipment_issues(items, templates), [])

    def test_duplicate_groups_are_checked_per_character(self):
        templates = {1: {"is_wearable": True, "equipment_group": "backpack"}}
        self.assertEqual(equipment_issues([worn(1, 1), worn(2, 1, character_id=5)], templates), [])

    def test_unknown_or_explicitly_nonwearable_items_cannot_hide_carried_weight(self):
        for definition in ({}, {"is_wearable": False}, {"is_wearable": False, "base_template_id": 2}):
            with self.subTest(definition=definition):
                issues = equipment_issues([worn(1, 1)], {1: definition, 2: {"is_wearable": True}})
                self.assertEqual(len(issues), 1)
                self.assertIn("нельзя надеть", issues[0][1].lower())

    def test_worn_stack_must_be_split_into_individual_items(self):
        templates = {1: {"is_wearable": True}}
        self.assertIn("количество 1", equipment_issues([worn(1, 1, quantity=2)], templates)[0][1])

    def test_explicit_accessories_without_a_group_are_allowed_together(self):
        self.assertEqual(
            equipment_issues([worn(1, 1), worn(2, 2)], {1: {"is_wearable": True}, 2: {"is_wearable": True}}), []
        )

    def test_inheritance_is_independent_for_permission_and_group(self):
        self.assertEqual(
            equipment_rule(2, {1: {"is_wearable": True, "equipment_group": "armor"}, 2: {"base_template_id": 1}}),
            (True, "armor"),
        )
        self.assertEqual(
            equipment_rule(
                2,
                {
                    1: {"is_wearable": True, "equipment_group": "armor"},
                    2: {"is_wearable": False, "base_template_id": 1},
                },
            ),
            (False, "armor"),
        )

    def test_missing_or_cyclic_base_never_grants_permission(self):
        self.assertEqual(equipment_rule(1, {1: {"base_template_id": 2}, 2: {"base_template_id": 1}}), (False, None))
        self.assertEqual(equipment_rule(1, {1: {"base_template_id": 99}}), (False, None))
