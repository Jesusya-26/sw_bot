import unittest

from sw_bot.modules.dossiers.contracts import DossierSnapshot, validate_snapshot


class DossierContractTests(unittest.TestCase):
    def test_snapshot_round_trip_preserves_missing_numbers_and_repeated_classes(self):
        snapshot = DossierSnapshot.from_dict(
            {
                "schema_version": 1,
                "profile": {"name": "Тест", "village": "konoha", "rank": "chunin"},
                "classes": ["Ремесленник", "Ремесленник"],
                "stats": [{"code": "agility", "base": "60", "bonus": "-5", "temporary": None}],
                "inventory": [
                    {
                        "key": "bag",
                        "name": "Рюкзак",
                        "is_container": True,
                        "quantity": "1",
                        "location": "carried",
                    }
                ],
            }
        )
        payload = snapshot.to_dict()
        self.assertIsNone(payload["wallet_ryo"])
        self.assertIsNone(payload["profile"]["age"])
        self.assertIsNone(payload["inventory"][0]["price_ryo"])
        self.assertEqual(payload["stats"][0]["bonus"], "-5")
        self.assertEqual(payload["classes"], ["Ремесленник", "Ремесленник"])
        self.assertEqual(DossierSnapshot.from_dict(payload).to_dict(), payload)
        payload["profile"]["name"] = "Changed"
        self.assertEqual(snapshot.profile["name"], "Тест")

    def test_unknown_fields_and_invalid_types_are_rejected(self):
        invalid = [
            {"schema_version": 3},
            {"schema_version": 1.0},
            {"unexpected": 1},
            {"wallet_ryo": True},
            {"profile": {"owner_user_id": 5}},
            {"profile": {"age": "14"}},
            {"stats": [{"code": "chakra", "base": "NaN"}]},
            {"inventory": [{"key": "x", "name": "x", "quantity": "one"}]},
            {"techniques": [{"kind": "combat", "name": "x", "status": "godmode"}]},
            {"inventory": [{"key": "x", "name": "x", "modifications": False}]},
            {"techniques": [{"kind": "combat", "name": "x", "rank": "X"}]},
        ]
        for payload in invalid:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                DossierSnapshot.from_dict(payload)

    def test_approval_rejects_broken_containment_and_missing_identity(self):
        snapshot = DossierSnapshot.from_dict(
            {
                "inventory": [
                    {"key": "a", "name": "A", "parent_key": "b", "is_container": True, "quantity": "1"},
                    {"key": "b", "name": "B", "parent_key": "a", "is_container": True, "quantity": "0"},
                ]
            }
        )
        issues = validate_snapshot(snapshot, for_approval=True)
        codes = {item.code for item in issues if item.blocking}
        self.assertTrue({"required_field", "inventory_cycle", "invalid_quantity"} <= codes)

    def test_parent_must_be_a_known_container_and_keys_unique(self):
        snapshot = DossierSnapshot.from_dict(
            {
                "inventory": [
                    {"key": "a", "name": "A", "quantity": "1"},
                    {"key": "b", "name": "B", "quantity": "1", "parent_key": "a"},
                    {"key": "b", "name": "Duplicate", "quantity": "1", "parent_key": "missing"},
                ]
            }
        )
        codes = {issue.code for issue in validate_snapshot(snapshot)}
        self.assertTrue({"duplicate_item_key", "invalid_parent", "unknown_parent"} <= codes)

    def test_duplicate_unique_sections_are_blocked_before_database_write(self):
        snapshot = DossierSnapshot.from_dict(
            {
                "techniques": [
                    {"kind": "combat", "name": "Замещение"},
                    {"kind": "combat", "name": "Замещение"},
                ],
                "mission_statistics": [{"rank": "D"}, {"rank": "D"}],
                "reputations": [{"village": "konoha", "value": "1"}, {"village": "konoha", "value": "2"}],
            }
        )
        codes = {issue.code for issue in validate_snapshot(snapshot) if issue.blocking}
        self.assertTrue({"duplicate_technique", "duplicate_mission_rank", "duplicate_reputation"} <= codes)

    def test_database_numeric_limits_are_reported_before_approval(self):
        snapshot = DossierSnapshot.from_dict(
            {
                "profile": {
                    "name": "Тест",
                    "height_cm": "0",
                    "weight_kg": "0",
                    "village": "none",
                    "rank": "genin",
                },
                "inventory": [
                    {
                        "key": "x",
                        "name": "Вещь",
                        "quantity": "1",
                        "location": "carried",
                        "durability": "101",
                        "pack_size": "0",
                        "is_container": True,
                        "capacity": "0",
                    }
                ],
            }
        )
        paths = {issue.path for issue in validate_snapshot(snapshot, for_approval=True) if issue.blocking}
        self.assertTrue(
            {
                "profile.height_cm",
                "profile.weight_kg",
                "inventory.0.durability",
                "inventory.0.pack_size",
                "inventory.0.capacity",
            }
            <= paths
        )

    def test_decimal_precision_and_integer_range_cannot_silently_change_at_commit(self):
        snapshot = DossierSnapshot.from_dict(
            {
                "profile": {
                    "name": "Тест",
                    "village": "none",
                    "rank": "genin",
                    "height_cm": "170.123",
                    "weight_kg": "65.1234",
                    "age": 2**31,
                },
                "stats": [{"code": "chakra", "base": "1.23456"}],
                "techniques": [
                    {
                        "kind": "combat",
                        "name": "Техника",
                        "chakra_control_required": "1.25",
                    }
                ],
                "inventory": [
                    {
                        "key": "x",
                        "name": "Вещь",
                        "quantity": "1",
                        "location": "carried",
                        "durability": "99.999",
                    }
                ],
            }
        )
        paths = {issue.path for issue in validate_snapshot(snapshot, for_approval=True) if issue.blocking}
        self.assertTrue(
            {
                "profile.height_cm",
                "profile.weight_kg",
                "profile.age",
                "stats.0.base",
                "techniques.0.chakra_control_required",
                "inventory.0.durability",
            }
            <= paths
        )
        valid = DossierSnapshot.from_dict(
            {
                "profile": {"height_cm": "170.1200", "weight_kg": "65.123"},
                "stats": [{"code": "chakra", "base": "999999999.999"}],
                "techniques": [{"kind": "combat", "name": "Техника", "chakra_control_required": "999.9"}],
            }
        )
        self.assertFalse(any(issue.code == "unrepresentable_number" for issue in validate_snapshot(valid)))


if __name__ == "__main__":
    unittest.main()
