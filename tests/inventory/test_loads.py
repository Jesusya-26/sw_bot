"""Exact inventory loads keep exterior weight and each capacity channel separate."""

import importlib
import unittest
from copy import deepcopy
from decimal import Decimal


class InventoryLoadTests(unittest.TestCase):
    def annotate(self, items):
        try:
            module = importlib.import_module("sw_bot.modules.inventory.loads")
        except ModuleNotFoundError:
            self.fail("The shared inventory load annotator is not implemented")
        return module.annotate_inventory_usage(items)

    def channel(self, item, kind, unit="weight", compartment=None):
        return next(
            row
            for row in item["usage"]["channels"]
            if row["kind"] == kind and row["unit"] == unit and row.get("compartment_index") == compartment
        )

    def test_carried_load_excludes_worn_and_nested_cargo(self):
        items = [
            {
                "key": "bag",
                "name": "Рюкзак",
                "weight": "0",
                "quantity": 1,
                "location": "equipped",
                "is_container": True,
                "capacity": 30,
            },
            {
                "key": "scroll",
                "weight": "5",
                "quantity": 1,
                "parent_key": "bag",
                "placement_kind": "stored",
                "capacity": 500,
                "container_profile": {"storage_kind": "sealing"},
            },
            {"key": "sealed", "weight": "250", "quantity": 1, "parent_key": "scroll", "placement_kind": "sealed"},
            {"key": "host", "weight": "10", "quantity": 1, "location": "carried"},
            {"key": "mounted", "weight": "3", "quantity": 2, "parent_key": "host", "placement_kind": "mounted"},
        ]
        summary = self.annotate(items)
        self.assertEqual(summary["carried"], {"used": Decimal(10), "complete": True})
        self.assertEqual(self.channel(items[0], "physical")["used"], Decimal(5))
        self.assertEqual(self.channel(items[1], "sealing")["used"], Decimal(250))
        self.assertEqual(items[1]["usage"]["physical_weight"]["used"], Decimal(5))

    def test_packet_projectiles_use_catalog_factor_not_purchase_pack_size_or_weight(self):
        items = [
            {
                "key": 1,
                "quantity": 1,
                "weight": 1,
                "capacity": 40,
                "container_profile": {"storage_kind": "physical", "capacity_unit": "projectile"},
            },
            {"key": 2, "parent_key": 1, "quantity": "0.5", "weight": 12, "projectiles_per_unit": 50, "pack_size": 1000},
        ]
        self.annotate(items)
        self.assertEqual(self.channel(items[0], "physical", "projectile")["used"], Decimal(25))
        self.assertEqual(items[0]["usage"]["physical_weight"]["used"], Decimal(7))

    def test_unknown_weight_preserves_known_subtotal_and_never_uses_instance_override(self):
        items = [
            {"key": "bag", "quantity": 1, "weight": 0, "capacity": 50, "location": "carried"},
            {"key": "known", "parent_key": "bag", "quantity": "0.2", "weight": "0.1"},
            {"key": "unknown", "parent_key": "bag", "quantity": 1, "weight": None, "unit_weight": 999},
        ]
        summary = self.annotate(items)
        self.assertEqual(summary["carried"], {"used": Decimal(0), "complete": True})
        self.assertEqual(summary["burden"], "normal")
        self.assertFalse(self.channel(items[0], "physical")["complete"])

    def test_missing_projectile_factor_is_unknown_even_with_known_weight(self):
        items = [
            {
                "key": 1,
                "quantity": 1,
                "weight": 1,
                "capacity": 40,
                "container_profile": {"storage_kind": "physical", "capacity_unit": "projectile"},
            },
            {"key": 2, "parent_key": 1, "quantity": 2, "weight": 12},
        ]
        self.annotate(items)
        self.assertFalse(self.channel(items[0], "physical", "projectile")["complete"])

    def test_fixed_puppet_and_sealed_remains_include_their_kit_once(self):
        items = [
            {
                "key": "scroll",
                "quantity": 1,
                "weight": 5,
                "location": "carried",
                "capacity": 500,
                "container_profile": {"storage_kind": "sealing"},
                "contained_characters": [{"placement_kind": "sealed"}],
            },
            {
                "key": "puppet",
                "parent_key": "scroll",
                "placement_kind": "sealed",
                "quantity": 1,
                "weight": None,
                "is_puppet": True,
            },
            {"key": "kit", "parent_key": "puppet", "quantity": 1, "weight": 500},
            {
                "key": "body",
                "parent_key": "scroll",
                "placement_kind": "sealed",
                "quantity": 1,
                "weight": None,
                "is_remains": True,
            },
        ]
        summary = self.annotate(items)
        self.assertEqual(summary["carried"]["used"], Decimal(5))
        self.assertEqual(self.channel(items[0], "sealing")["used"], Decimal(300))
        self.assertTrue(self.channel(items[0], "sealing")["complete"])

    def test_compartments_slots_techniques_and_occupants_have_independent_units(self):
        items = [
            {
                "key": 1,
                "quantity": 1,
                "weight": 0,
                "capacity": 30,
                "container_profile": {"storage_kind": "physical", "compartment_count": 2, "max_occupants": 1},
                "mount_host": {"slot_capacity": 4},
                "sealing_profile": {"capacity": 100, "allows_techniques": True},
                "sealed_technique": {"technique": {"name": "Луч"}},
                "contained_characters": [{"placement_kind": "stored", "compartment_index": 2}],
            },
            {
                "key": 2,
                "parent_key": 1,
                "quantity": 1,
                "weight": 2,
                "placement_kind": "mounted",
                "installation": {"slot_cost": 3},
            },
            {"key": 3, "parent_key": 1, "quantity": 1, "weight": 6, "placement_kind": "stored", "compartment_index": 1},
        ]
        self.annotate(items)
        self.assertEqual(self.channel(items[0], "physical", compartment=1)["used"], Decimal(6))
        self.assertEqual(self.channel(items[0], "physical", compartment=2)["used"], Decimal(100))
        self.assertEqual(self.channel(items[0], "mounts", "slot")["used"], Decimal(3))
        self.assertEqual(self.channel(items[0], "techniques", "technique")["used"], Decimal(1))
        self.assertEqual(self.channel(items[0], "occupants", "character", 2)["used"], Decimal(1))

    def test_unbounded_projectiles_do_not_consume_bounded_equipment_capacity(self):
        items = [
            {
                "key": 1,
                "quantity": 1,
                "weight": 5,
                "capacity": 30,
                "container_profile": {"storage_kind": "sealing", "projectiles_are_unbounded": True},
            },
            {
                "key": 2,
                "parent_key": 1,
                "placement_kind": "sealed",
                "quantity": 10,
                "weight": 1,
                "projectiles_per_unit": 50,
            },
            {"key": 3, "parent_key": 1, "placement_kind": "sealed", "quantity": 1, "weight": 20},
        ]
        self.annotate(items)
        self.assertEqual(self.channel(items[0], "sealing")["used"], Decimal(20))
        projectiles = self.channel(items[0], "sealing", "projectile")
        self.assertEqual(projectiles["used"], Decimal(500))
        self.assertEqual(projectiles["capacity_mode"], "unbounded")

    def test_all_equipped_items_are_excluded_from_carried(self):
        items = [
            {"quantity": 1, "weight": 200, "location": "equipped", "category": "clothing"},
            {"quantity": 1, "weight": 100, "location": "equipped", "category": "armor"},
            {"quantity": 1, "weight": 10, "location": "equipped", "category": "weapon"},
            {"quantity": 1, "weight": 20, "location": "carried", "category": "armor"},
            {"quantity": 1, "weight": 999, "location": "storage"},
            {"quantity": 1, "weight": 999, "location": "carried", "is_deployed": True},
        ]
        self.assertEqual(self.annotate(items)["carried"]["used"], Decimal(20))

    def test_burden_thresholds_are_strict_and_soft(self):
        for weight, burden in (("100", "normal"), ("100.001", "slowed"), ("200", "slowed"), ("200.001", "immobile")):
            with self.subTest(weight=weight):
                items = [{"quantity": 1, "weight": weight, "location": "carried"}]
                self.assertEqual(self.annotate(items)["burden"], burden)

    def test_cycles_and_missing_quantities_mark_load_unknown_without_recursion(self):
        items = [
            {"key": 1, "parent_key": 2, "weight": 1, "quantity": 1},
            {"key": 2, "parent_key": 1, "weight": 1, "quantity": 1},
            {"weight": 5, "location": "carried"},
        ]
        self.annotate(items)
        self.assertFalse(items[0]["usage"]["physical_weight"]["complete"])
        self.assertFalse(items[2]["usage"]["physical_weight"]["complete"])

    def test_reannotation_changes_no_source_data_and_has_no_stale_totals(self):
        items = [{"quantity": 1, "weight": "0.1", "location": "carried"}]
        original = deepcopy(items)
        self.annotate(items)
        items[0]["quantity"] = 3
        self.assertEqual(self.annotate(items)["carried"]["used"], Decimal("0.3"))
        self.assertEqual(
            {key: value for key, value in items[0].items() if key != "usage"}, {**original[0], "quantity": 3}
        )

    def test_technique_only_carrier_does_not_invent_a_physical_storage_channel(self):
        items = [
            {
                "quantity": 1,
                "weight": 1,
                "sealing_profile": {"allows_techniques": True},
                "sealed_technique": {"technique": {"name": "Луч"}},
            }
        ]
        self.annotate(items)
        self.assertEqual([row["kind"] for row in items[0]["usage"]["channels"]], ["techniques"])

    def test_worn_armor_and_its_mounted_kit_are_excluded_from_carried(self):
        items = [
            {"key": "armor", "weight": 80, "quantity": 1, "location": "equipped", "category": "armor"},
            {"key": "kit", "parent_key": "armor", "weight": 6, "quantity": 2, "placement_kind": "mounted"},
        ]
        self.assertEqual(self.annotate(items)["carried"]["used"], Decimal(0))

    def test_sealed_technique_fills_carrier_without_changing_its_weight(self):
        items = [
            {
                "key": "scroll",
                "weight": 50,
                "quantity": 1,
                "location": "carried",
                "capacity": 500,
                "container_profile": {"storage_kind": "sealing", "allows_items": True, "allows_techniques": True},
                "sealed_technique": {"technique": {"name": "Луч"}},
            },
            {
                "key": "empty",
                "weight": 10,
                "quantity": 1,
                "location": "storage",
                "capacity": 100,
                "container_profile": {"storage_kind": "sealing", "allows_techniques": True},
            },
        ]
        summary = self.annotate(items)
        self.assertEqual(self.channel(items[0], "sealing")["used"], Decimal(500))
        self.assertEqual(self.channel(items[1], "sealing")["used"], Decimal(0))
        self.assertEqual(summary["carried"]["used"], Decimal(50))

    def test_nested_loads_do_not_change_top_level_99(self):
        items = [
            {"key": "loose", "weight": 49, "quantity": 1, "location": "carried"},
            {
                "key": "scroll",
                "weight": 50,
                "quantity": 1,
                "location": "carried",
                "capacity": 500,
                "container_profile": {"storage_kind": "sealing"},
            },
            {"key": "cargo", "weight": 200, "quantity": 1, "parent_key": "scroll", "placement_kind": "sealed"},
            {"key": "bag", "weight": 0, "quantity": 1, "location": "equipped", "capacity": 50},
            {"key": "nested", "weight": 40, "quantity": 1, "parent_key": "bag"},
            {"key": "worn", "weight": 41, "quantity": 1, "location": "equipped"},
        ]
        self.assertEqual(self.annotate(items)["carried"], {"used": Decimal(99), "complete": True})
        self.assertEqual(self.channel(items[1], "sealing")["used"], Decimal(200))
        self.assertEqual(self.channel(items[3], "physical")["used"], Decimal(40))

    def test_large_compartment_count_keeps_occupied_later_compartments(self):
        items = [
            {
                "key": 1,
                "quantity": 1,
                "weight": 0,
                "capacity": 30,
                "container_profile": {"storage_kind": "physical", "compartment_count": 101},
            },
            {"key": 2, "parent_key": 1, "quantity": 1, "weight": 12, "compartment_index": 101},
        ]
        self.annotate(items)
        self.assertIn(101, [channel["compartment_index"] for channel in items[0]["usage"]["channels"]])
        self.assertEqual(self.channel(items[0], "physical", compartment=101)["used"], Decimal(12))

    def test_mount_only_host_does_not_invent_a_physical_storage_channel(self):
        items = [
            {"key": 1, "quantity": 1, "weight": 10, "mount_host": {"slot_capacity": 2}},
            {
                "key": 2,
                "parent_key": 1,
                "quantity": 1,
                "weight": 2,
                "placement_kind": "mounted",
                "component_profile": {"slot_cost": 1},
            },
        ]
        self.annotate(items)
        channels = items[0]["usage"]["channels"]
        self.assertEqual([channel["kind"] for channel in channels], ["mounts"])
        self.assertEqual(channels[0]["used"], Decimal(1))
        self.assertTrue(channels[0]["complete"])
