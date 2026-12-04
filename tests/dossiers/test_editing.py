import unittest

from sw_bot.modules.dossiers.contracts import DossierSnapshot
from sw_bot.modules.dossiers.editing import editable_fields, set_field


class DossierEditingTests(unittest.TestCase):
    def test_corrections_are_typed_and_do_not_mutate_the_previous_snapshot(self):
        snapshot = DossierSnapshot.from_dict(
            {"profile": {"name": "До"}, "stats": [{"code": "agility", "base": "60"}], "wallet_ryo": 1}
        )
        fields = {field.path: field for field in editable_fields(snapshot)}
        self.assertEqual(fields["profile.name"].label, "Имя")
        self.assertIn("Ловкость", fields["stats.0.bonus"].label)
        corrected = set_field(snapshot, "profile.age", "14")
        corrected = set_field(corrected, "stats.0.bonus", "-5,5")
        corrected = set_field(corrected, "wallet_ryo", "4398")
        self.assertEqual(corrected.profile["age"], 14)
        self.assertEqual(corrected.stats[0]["bonus"], "-5.5")
        self.assertEqual(corrected.wallet_ryo, 4398)
        self.assertIsNone(snapshot.profile["age"])
        self.assertIsNone(snapshot.stats[0]["bonus"])

    def test_unsafe_paths_and_invalid_values_are_rejected(self):
        snapshot = DossierSnapshot.from_dict({"profile": {"name": "Тест"}})
        for path, value in [
            ("profile.owner_user_id", "3"),
            ("__dict__", "x"),
            ("stats.-1.base", "1"),
            ("schema_version", "2"),
            ("profile.age", "fourteen"),
            ("wallet_ryo", "-1"),
        ]:
            with self.subTest(path=path), self.assertRaises(ValueError):
                set_field(snapshot, path, value)

    def test_missing_value_can_be_explicitly_cleared(self):
        snapshot = DossierSnapshot.from_dict({"profile": {"age": 14}})
        corrected = set_field(snapshot, "profile.age", "—")
        self.assertIsNone(corrected.profile["age"])


if __name__ == "__main__":
    unittest.main()
