"""Keep permanent craft effects distinct from consumable talent seals."""

import unittest
from copy import deepcopy

from sw_bot.modules.dossiers.contracts import DossierSnapshot, validate_snapshot
from sw_bot.modules.dossiers.parser import parse_dossier
from tests.dossiers.test_inventory_contract_v2 import personal_inventory


def talent_payload():
    payload = personal_inventory()
    payload["inventory"] = payload["inventory"][:1]
    item = payload["inventory"][0]
    item["sealing_profile"].update(allows_items=False, sealing_technique=None)
    item["sealed_technique"] = {
        "technique": {"name": "Вспышка", "rank": "C"},
        "source_feature_key": "talent-1",
        "sealed_by": "Игрок",
    }
    return payload


class ItemTechniqueRulesTests(unittest.TestCase):
    def test_parsed_craft_technique_is_permanent_at_half_strength(self):
        snapshot = parse_dossier(
            "ИМЯ: Тест\nИнвентарь\nС собой:\n• Катана с ремесленной техникой «Прочность [C]» ×1"
        ).candidates[0]
        modification = snapshot.inventory[0]["modifications"][0]
        self.assertEqual("craft", modification["modification_type"])
        self.assertIs(True, modification["properties"].get("permanent"))
        self.assertEqual("0.5", modification["properties"].get("power_multiplier"))

    def test_talent_does_not_replace_the_payload_sealing_operation(self):
        payload = talent_payload()
        original = deepcopy(payload)
        snapshot = DossierSnapshot.from_dict(payload)
        self.assertIn(
            ("required_field", "inventory.0.sealed_technique.sealing_technique"),
            {(issue.code, issue.path) for issue in validate_snapshot(snapshot, for_approval=True)},
        )
        self.assertFalse(validate_snapshot(snapshot))
        self.assertEqual("talent-1", snapshot.inventory[0]["sealed_technique"]["source_feature_key"])
        self.assertIsNone(snapshot.inventory[0]["sealed_technique"]["sealing_technique"])
        self.assertEqual(original, payload)

    def test_talent_payload_requires_an_explicit_sufficient_operation_rank(self):
        for operation_rank, expected in (
            (None, "required_field"),
            ("D", "sealing_operation_rank"),
            ("C", None),
        ):
            with self.subTest(operation_rank=operation_rank):
                payload = talent_payload()
                payload["inventory"][0]["sealed_technique"]["sealing_technique"] = {
                    "name": "Запечатывание атак",
                    "rank": operation_rank,
                }
                issues = validate_snapshot(DossierSnapshot.from_dict(payload), for_approval=True)
                if expected:
                    self.assertIn(
                        (expected, "inventory.0.sealed_technique.sealing_technique.rank"),
                        {(issue.code, issue.path) for issue in issues},
                    )
                else:
                    self.assertFalse(issues)

    def test_talent_basis_requires_an_existing_matching_unique_talent(self):
        for mutation, expected_code in (
            ("missing", "unknown_feature"),
            ("different", "sealing_feature_mismatch"),
            ("wrong_type", "invalid_sealing_feature"),
            ("inactive", "invalid_sealing_feature"),
            ("no_profile", "required_field"),
        ):
            with self.subTest(mutation=mutation):
                payload = talent_payload()
                item = payload["inventory"][0]
                if mutation == "missing":
                    item["sealed_technique"]["source_feature_key"] = "missing"
                elif mutation == "different":
                    payload["features"].append({"key": "other", "name": "Иной талант", "feature_type": "unique_talent"})
                    item["sealed_technique"]["source_feature_key"] = "other"
                elif mutation == "wrong_type":
                    payload["features"][0]["feature_type"] = "injury"
                elif mutation == "inactive":
                    payload["features"][0]["is_active"] = False
                else:
                    item.pop("sealing_profile")
                issues = validate_snapshot(DossierSnapshot.from_dict(payload), for_approval=True)
                self.assertIn(expected_code, {issue.code for issue in issues})

    def test_talent_does_not_replace_the_equipment_sealing_operation(self):
        payload = personal_inventory()
        payload["inventory"][0]["sealing_profile"]["sealing_technique"] = None
        issues = validate_snapshot(DossierSnapshot.from_dict(payload), for_approval=True)
        self.assertIn(
            ("required_field", "inventory.0.sealing_profile.sealing_technique"),
            {(issue.code, issue.path) for issue in issues},
        )

    def test_craft_and_sealed_payload_are_rejected_without_deleting_either(self):
        payload = talent_payload()
        payload["inventory"][0]["modifications"] = [
            {"name": "Прочность", "modification_type": "craft", "description": "Работа мастера"}
        ]
        snapshot = DossierSnapshot.from_dict(payload)
        before = snapshot.to_dict()
        for approval in (False, True):
            issues = validate_snapshot(snapshot, for_approval=approval)
            conflict = next(issue for issue in issues if issue.code == "craft_sealed_technique_conflict")
            self.assertEqual("inventory.0.sealed_technique", conflict.path)
            self.assertTrue(conflict.blocking)
        self.assertEqual(before, snapshot.to_dict())

    def test_payload_counts_as_one_sealing_level_inside_another_seal(self):
        payload = talent_payload()
        outer = deepcopy(payload["inventory"][0])
        outer.update(key="outer", name="Внешний носитель")
        outer.pop("sealed_technique")
        outer["sealing_profile"].update(allows_items=True, sealing_technique={"name": "Снаряжение", "rank": "A"})
        payload["inventory"][0].update(parent_key="outer", location=None, placement_kind="sealed")
        payload["inventory"].append(outer)
        issues = validate_snapshot(DossierSnapshot.from_dict(payload), for_approval=True)
        self.assertIn("sealing_depth", {issue.code for issue in issues})
