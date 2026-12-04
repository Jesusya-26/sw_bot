"""Contracts for personal inventory capabilities without catalog mutations."""

import unittest
from copy import deepcopy

from sw_bot.modules.catalogs.references import import_references
from sw_bot.modules.dossiers.contracts import DossierSnapshot, validate_snapshot


def personal_inventory():
    return {
        "schema_version": 2,
        "profile": {"name": "Игрок", "village": "none", "rank": "genin"},
        "features": [{"key": "talent-1", "name": "Предметные печати", "feature_type": "unique_talent"}],
        "inventory": [
            {
                "key": "carrier",
                "name": "Личный дротик",
                "catalog_name": "Дротик",
                "quantity": "1",
                "location": "carried",
                "is_container": False,
                "sealing_profile": {
                    "source_feature_key": "talent-1",
                    "allowed_character": "self",
                    "carrier_size_class": "small",
                    "equivalent_paper_grade": "sheet",
                    "capacity": "10",
                    "capacity_mode": "bounded",
                    "compartment_count": 1,
                    "allows_items": True,
                    "allows_artifacts": False,
                    "allows_characters": False,
                    "allows_remains": False,
                    "allows_techniques": True,
                    "supports_stasis": False,
                    "max_technique_rank": "C",
                    "sealing_technique": {"name": "Запечатывание снаряжения", "rank": "A"},
                },
            },
            {
                "key": "cargo",
                "name": "Печать",
                "quantity": "6",
                "parent_key": "carrier",
                "placement_kind": "sealed",
            },
            {
                "key": "arm",
                "name": "Протез",
                "quantity": "1",
                "location": "carried",
                "mount_host": {"slot_capacity": 2, "part_kind": "limb"},
            },
            {
                "key": "mechanism",
                "name": "Механизм",
                "quantity": "1",
                "parent_key": "arm",
                "placement_kind": "mounted",
            },
        ],
    }


class InventoryContractV2Tests(unittest.TestCase):
    def test_v2_round_trip_keeps_instance_capabilities_separate(self):
        snapshot = DossierSnapshot.from_dict(personal_inventory())
        self.assertEqual(snapshot.schema_version, 2)
        self.assertFalse(snapshot.inventory[0]["is_container"])
        self.assertEqual(snapshot.inventory[0]["sealing_profile"]["capacity"], "10")
        self.assertEqual(DossierSnapshot.from_dict(snapshot.to_dict()).to_dict(), snapshot.to_dict())
        self.assertFalse(validate_snapshot(snapshot, for_approval=True))

    def test_v1_round_trip_does_not_gain_v2_fields_or_semantics(self):
        snapshot = DossierSnapshot.from_dict({"inventory": [{"key": "a", "name": "Сумка", "is_container": True}]})
        self.assertEqual(snapshot.schema_version, 1)
        self.assertNotIn("catalog_name", snapshot.inventory[0])
        self.assertNotIn("key", DossierSnapshot.from_dict({"features": [{"name": "Талант"}]}).features[0])
        self.assertEqual(DossierSnapshot.from_dict(snapshot.to_dict()).to_dict(), snapshot.to_dict())

    def test_missing_or_removed_feature_blocks_personal_profile(self):
        payload = personal_inventory()
        payload["features"] = []
        paths = {row.path for row in validate_snapshot(DossierSnapshot.from_dict(payload), for_approval=True)}
        self.assertIn("inventory.0.sealing_profile.source_feature_key", paths)
        payload = personal_inventory()
        payload["inventory"][0]["sealing_profile"] = {"capacity": "10"}
        snapshot = DossierSnapshot.from_dict(payload)
        self.assertIsNone(snapshot.inventory[0]["sealing_profile"]["source_feature_key"])
        self.assertTrue(validate_snapshot(snapshot, for_approval=True))

    def test_parent_channel_is_checked_and_does_not_enable_other_channels(self):
        for index, placement in ((1, "stored"), (3, "sealed")):
            payload = personal_inventory()
            payload["inventory"][index]["placement_kind"] = placement
            paths = {row.path for row in validate_snapshot(DossierSnapshot.from_dict(payload), for_approval=True)}
            self.assertIn(f"inventory.{index}.parent_key", paths)

    def test_nested_sealing_and_stacked_hosts_are_rejected(self):
        payload = personal_inventory()
        payload["inventory"][1]["sealing_profile"] = deepcopy(payload["inventory"][0]["sealing_profile"])
        payload["inventory"].append(
            {
                "key": "inner",
                "name": "Печать",
                "quantity": "1",
                "parent_key": "cargo",
                "placement_kind": "sealed",
            }
        )
        codes = {row.code for row in validate_snapshot(DossierSnapshot.from_dict(payload), for_approval=True)}
        self.assertIn("sealing_depth", codes)
        self.assertIn("concrete_item_required", codes)

    def test_payload_is_rank_checked_without_checking_equipment_operation_rank(self):
        payload = personal_inventory()
        payload["inventory"] = payload["inventory"][:1]
        payload["inventory"][0]["sealed_technique"] = {
            "technique": {"name": "Вспышка", "rank": "C", "technique_type": "attack"},
            "sealing_technique": {"name": "Запечатывание атак", "rank": "C"},
            "sealed_by": "Игрок",
        }
        snapshot = DossierSnapshot.from_dict(payload)
        self.assertFalse(validate_snapshot(snapshot, for_approval=True))
        self.assertFalse(snapshot.techniques)
        payload["inventory"][0]["sealed_technique"]["technique"]["rank"] = "B"
        self.assertIn(
            "sealed_technique_rank",
            {row.code for row in validate_snapshot(DossierSnapshot.from_dict(payload), for_approval=True)},
        )

    def test_personal_payload_requires_a_sufficient_sealing_operation_at_approval(self):
        for operation_rank, expected_code in (
            (None, "required_field"),
            ("E", "sealing_operation_rank"),
            ("C", None),
        ):
            with self.subTest(operation_rank=operation_rank):
                payload = personal_inventory()
                payload["inventory"] = payload["inventory"][:1]
                filling = {"technique": {"name": "Вспышка", "rank": "C"}}
                if operation_rank:
                    filling["sealing_technique"] = {"name": "Запечатывание атак", "rank": operation_rank}
                payload["inventory"][0]["sealed_technique"] = filling
                snapshot = DossierSnapshot.from_dict(payload)
                issues = validate_snapshot(snapshot, for_approval=True)
                if expected_code:
                    self.assertIn(expected_code, {row.code for row in issues})
                    self.assertTrue(
                        any(row.path.startswith("inventory.0.sealed_technique.sealing_technique") for row in issues)
                    )
                else:
                    self.assertFalse(issues)
                if operation_rank is None:
                    self.assertFalse(validate_snapshot(snapshot))

    def test_intrinsic_prepared_payload_does_not_require_a_personal_operation(self):
        snapshot = DossierSnapshot.from_dict(
            {
                "schema_version": 2,
                "profile": {"name": "Игрок", "village": "none", "rank": "genin"},
                "inventory": [
                    {
                        "key": "a",
                        "name": "Готовый свиток",
                        "quantity": "1",
                        "location": "carried",
                        "is_container": True,
                        "sealed_technique": {"technique": {"name": "Вспышка", "rank": "C"}},
                    }
                ],
            }
        )
        self.assertFalse(validate_snapshot(snapshot, for_approval=True))

    def test_catalog_may_supply_an_unknown_payload_rank(self):
        payload = personal_inventory()
        payload["inventory"] = payload["inventory"][:1]
        payload["inventory"][0]["sealed_technique"] = {
            "technique": {"name": "Вспышка"},
            "sealing_technique": {"name": "Запечатывание атак", "rank": "C"},
        }
        self.assertFalse(validate_snapshot(DossierSnapshot.from_dict(payload), for_approval=True))

    def test_personal_operation_rank_is_required_before_catalog_resolution(self):
        payload = personal_inventory()
        payload["inventory"] = payload["inventory"][:1]
        payload["inventory"][0]["sealed_technique"] = {
            "technique": {"name": "Вспышка", "rank": "C"},
            "sealing_technique": {"name": "Запечатывание атак"},
        }
        self.assertIn(
            ("required_field", "inventory.0.sealed_technique.sealing_technique.rank"),
            {
                (issue.code, issue.path)
                for issue in validate_snapshot(DossierSnapshot.from_dict(payload), for_approval=True)
            },
        )

    def test_identically_filled_leaf_groups_allow_whole_instances(self):
        for filled in (False, True):
            for quantity in ("1", "2", "3.000"):
                with self.subTest(quantity=quantity, filled=filled):
                    payload = personal_inventory()
                    payload["inventory"] = payload["inventory"][:1]
                    payload["inventory"][0]["quantity"] = quantity
                    if filled:
                        payload["inventory"][0]["sealed_technique"] = {
                            "technique": {"name": "Вспышка", "rank": "C", "technique_type": "attack"},
                            "sealing_technique": {"name": "Запечатывание атак", "rank": "C"},
                        }
                    self.assertFalse(validate_snapshot(DossierSnapshot.from_dict(payload), for_approval=True))

    def test_personal_profile_leaf_groups_reject_fractional_instances(self):
        for filled in (False, True):
            with self.subTest(filled=filled):
                payload = personal_inventory()
                payload["inventory"] = payload["inventory"][:1]
                payload["inventory"][0]["quantity"] = "1.5"
                if filled:
                    payload["inventory"][0]["sealed_technique"] = {
                        "technique": {"name": "Вспышка", "rank": "C"},
                        "sealing_technique": {"name": "Запечатывание атак", "rank": "C"},
                    }
                paths = {row.path for row in validate_snapshot(DossierSnapshot.from_dict(payload), for_approval=True)}
                self.assertIn("inventory.0.quantity", paths)

    def test_empty_mount_host_still_requires_one_instance(self):
        payload = personal_inventory()
        payload["inventory"] = payload["inventory"][2:3]
        payload["inventory"][0]["quantity"] = "2"
        issues = validate_snapshot(DossierSnapshot.from_dict(payload), for_approval=True)
        self.assertIn("concrete_item_required", {row.code for row in issues})

    def test_invalid_nested_values_never_become_arbitrary_json_capabilities(self):
        for field, value in (("slot_capacity", True), ("slot_capacity", "2"), ("part_kind", "godmode")):
            payload = personal_inventory()
            payload["inventory"][2]["mount_host"][field] = value
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                DossierSnapshot.from_dict(payload)
        payload = personal_inventory()
        payload["inventory"][0]["sealing_profile"]["owner_user_id"] = 1
        with self.assertRaises(ValueError):
            DossierSnapshot.from_dict(payload)

    def test_intrinsic_container_metadata_keeps_its_capacity_separate_from_personal_storage(self):
        for personal in (False, True):
            with self.subTest(personal=personal):
                payload = personal_inventory()
                bag = payload["inventory"][0]
                bag.update(name="Сумка", catalog_name="Сумка", is_container=True, capacity="30")
                if not personal:
                    bag.pop("sealing_profile")
                refs = {
                    path: metadata
                    for path, _, _, metadata in import_references(DossierSnapshot.from_dict(payload).to_dict())
                }
                self.assertTrue(refs["inventory.0.name"]["is_container"])
                self.assertEqual(refs["inventory.0.name"]["capacity"], "30")
                self.assertNotEqual(refs["inventory.0.name"]["capacity"], "10")

    def test_catalog_references_use_base_name_and_typed_technique_paths(self):
        payload = personal_inventory()
        payload["inventory"][0]["description"] = "Личная вместимость и подпись"
        payload["inventory"][0]["unit_weight"] = "2"
        payload["inventory"][0]["sealed_technique"] = {
            "technique": {"name": "Вспышка", "rank": "C", "technique_type": "attack"},
            "sealing_technique": {"name": "Печать атаки", "rank": "B"},
            "sealed_by": "Игрок",
        }
        refs = {
            path: (kind, name, metadata)
            for path, kind, name, metadata in import_references(DossierSnapshot.from_dict(payload).to_dict())
        }
        self.assertEqual(refs["inventory.0.name"][1], "Дротик")
        for name in (
            "is_container",
            "capacity",
            "description",
            "mount_host",
            "sealing_profile",
            "unit_weight",
        ):
            self.assertNotIn(name, refs["inventory.0.name"][2])
        self.assertEqual(
            refs["inventory.0.sealing_profile.sealing_technique"][:2], ("combat", "Запечатывание снаряжения")
        )
        self.assertEqual(refs["inventory.0.sealed_technique.technique"][:2], ("combat", "Вспышка"))
        self.assertEqual(refs["inventory.0.sealed_technique.sealing_technique"][:2], ("combat", "Печать атаки"))
        self.assertEqual(
            refs["inventory.0.sealed_technique.sealed_by"],
            ("author", "Игрок", {"self_name": "Игрок", "requires_self": True}),
        )
