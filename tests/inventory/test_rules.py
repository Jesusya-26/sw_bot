"""Confirmed puppet thread limits and sealing capacity rules."""

import unittest
from dataclasses import FrozenInstanceError
from decimal import Decimal

from sw_bot.modules.inventory.rules import LoadNode, required_threads, sealing_load, supported_slots


class PuppetThreadRuleTests(unittest.TestCase):
    def test_supported_slots_include_zero_and_each_extra_thread(self):
        for threads, expected in ((0, 0), (1, 5), (2, 8), (3, 11), (10, 32)):
            with self.subTest(threads=threads):
                self.assertEqual(expected, supported_slots(threads))

    def test_required_threads_round_up_at_capacity_boundaries(self):
        for slots, expected in ((0, 0), (1, 1), (5, 1), (6, 2), (8, 2), (9, 3), (11, 3), (12, 4)):
            with self.subTest(slots=slots):
                self.assertEqual(expected, required_threads(slots))

    def test_hiruko_requires_three_threads_for_ten_slots(self):
        self.assertEqual(3, required_threads(10))
        self.assertEqual(11, supported_slots(3))
        self.assertEqual(8, supported_slots(2))

    def test_thread_calculation_preserves_large_integer_precision(self):
        self.assertEqual(10**100, required_threads(3 * 10**100 + 2))

    def test_thread_functions_reject_invalid_counts(self):
        for function in (supported_slots, required_threads):
            for count in (True, False, -1, 1.0, Decimal("1"), "1", None):
                with self.subTest(function=function.__name__, count=count), self.assertRaises(ValueError):
                    function(count)


class SealingLoadRuleTests(unittest.TestCase):
    def test_empty_contents_have_zero_load(self):
        self.assertEqual(Decimal(0), sealing_load(()))

    def test_item_load_adds_own_stack_and_nested_contents(self):
        bag = LoadNode(
            "item",
            unit_weight=Decimal("2.5"),
            contents=(
                LoadNode("item", unit_weight=Decimal("0.5"), quantity=Decimal(6)),
                LoadNode(
                    "item",
                    unit_weight=Decimal(1),
                    contents=(LoadNode("item", unit_weight=Decimal(4), quantity=Decimal("1.5")),),
                ),
            ),
        )
        self.assertEqual(Decimal("12.5"), sealing_load(iter((bag,))))

    def test_person_and_twenty_units_of_gear_consume_one_hundred(self):
        person = LoadNode("character", contents=(LoadNode("item", unit_weight=Decimal(20)),))
        self.assertEqual(Decimal(100), sealing_load((person,)))

    def test_remains_consume_one_hundred_including_equipment(self):
        remains = LoadNode("remains", contents=(LoadNode("item", unit_weight=Decimal(20)),))
        self.assertEqual(Decimal(100), sealing_load((remains,)))

    def test_puppet_load_includes_components_and_ammunition(self):
        puppet = LoadNode(
            "puppet",
            contents=(
                LoadNode("item", unit_weight=Decimal(40)),
                LoadNode("item", unit_weight=Decimal(2), quantity=Decimal(30)),
            ),
        )
        self.assertEqual(Decimal(100), sealing_load((puppet,)))

    def test_separately_placed_fixed_targets_each_consume_one_hundred(self):
        targets = (LoadNode("character"), LoadNode("remains"), LoadNode("puppet"))
        self.assertEqual(Decimal(300), sealing_load(targets))

    def test_unknown_child_weight_is_unneeded_inside_a_fixed_target(self):
        unknown_gear = LoadNode("item", contents=(LoadNode("item"),))
        for kind in ("character", "remains", "puppet"):
            with self.subTest(kind=kind):
                self.assertEqual(Decimal(100), sealing_load((LoadNode(kind, contents=(unknown_gear,)),)))

    def test_unknown_required_item_weight_is_rejected(self):
        for item in (
            LoadNode("item"),
            LoadNode("item", unit_weight=Decimal(1), contents=(LoadNode("item"),)),
        ):
            with self.subTest(item=item), self.assertRaises(ValueError):
                sealing_load((item,))

    def test_zero_weight_is_valid_and_distinct_from_unknown_weight(self):
        self.assertEqual(Decimal(0), sealing_load((LoadNode("item", unit_weight=Decimal(0)),)))

    def test_fixed_targets_cannot_be_stacks(self):
        for kind in ("character", "remains", "puppet"):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                sealing_load((LoadNode(kind, quantity=Decimal(2)),))

    def test_invalid_quantities_are_rejected(self):
        for quantity in (Decimal(0), Decimal(-1), Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity")):
            with self.subTest(quantity=quantity), self.assertRaises(ValueError):
                sealing_load((LoadNode("item", unit_weight=Decimal(1), quantity=quantity),))

    def test_invalid_known_weights_are_rejected(self):
        for weight in (Decimal(-1), Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity")):
            with self.subTest(weight=weight), self.assertRaises(ValueError):
                sealing_load((LoadNode("item", unit_weight=weight),))

    def test_invalid_child_quantities_are_rejected_under_fixed_targets(self):
        with self.assertRaises(ValueError):
            sealing_load((LoadNode("character", contents=(LoadNode("item", quantity=Decimal(0)),)),))

    def test_unknown_target_kinds_are_rejected(self):
        with self.assertRaises(ValueError):
            sealing_load((LoadNode("room", unit_weight=Decimal(1)),))

    def test_load_nodes_are_immutable(self):
        node = LoadNode("character")
        with self.assertRaises(FrozenInstanceError):
            node.quantity = Decimal(2)


if __name__ == "__main__":
    unittest.main()
