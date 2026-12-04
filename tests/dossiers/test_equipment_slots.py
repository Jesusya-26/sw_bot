"""Equipped placement is sufficient without inventing a body slot or item mass."""

import unittest

from sw_bot.modules.dossiers.contracts import DossierSnapshot, validate_snapshot


class EquipmentSlotContractTests(unittest.TestCase):
    def snapshot(self, item, *, version=2):
        return DossierSnapshot.from_dict(
            {
                "schema_version": version,
                "profile": {"name": "Игрок", "village": "none", "rank": "genin"},
                "inventory": [{"key": "item", "name": "Кулон", "quantity": "1", **item}],
            }
        )

    def test_equipped_item_needs_no_descriptive_slot_or_invented_measurements(self):
        for version in (1, 2):
            for category in (None, "armor", "clothing", "container", "tool"):
                with self.subTest(version=version, category=category):
                    snapshot = self.snapshot({"location": "equipped", "category": category}, version=version)
                    self.assertFalse(validate_snapshot(snapshot, for_approval=True))
                    item = snapshot.inventory[0]
                    self.assertIsNone(item["equipment_slot"])
                    self.assertIsNone(item["weight"])
                    self.assertEqual("equipped", item["location"])
                    self.assertEqual(category, item["category"])

    def test_equipped_item_preserves_a_source_described_slot_without_a_body_slot_enum(self):
        snapshot = self.snapshot({"location": "equipped", "equipment_slot": "на шнурке под воротником"})
        self.assertFalse(validate_snapshot(snapshot, for_approval=True))
        self.assertEqual("на шнурке под воротником", snapshot.inventory[0]["equipment_slot"])

    def test_slot_requires_an_equipped_root_item(self):
        for version in (1, 2):
            for location in ("carried", "storage", None):
                with self.subTest(version=version, location=location):
                    snapshot = self.snapshot({"location": location, "equipment_slot": "на шее"}, version=version)
                    self.assertIn(
                        "inventory.0.equipment_slot",
                        {issue.path for issue in validate_snapshot(snapshot) if issue.blocking},
                    )

    def test_nested_item_cannot_carry_a_descriptive_equipment_slot(self):
        for version in (1, 2):
            for location in (None, "equipped"):
                with self.subTest(version=version, location=location):
                    snapshot = self.snapshot(
                        {"parent_key": "bag", "location": location, "equipment_slot": "на шее"}, version=version
                    )
                    self.assertIn(
                        "inventory.0.equipment_slot",
                        {issue.path for issue in validate_snapshot(snapshot) if issue.blocking},
                    )


if __name__ == "__main__":
    unittest.main()
