"""Personal-carrier talent and the actual sealing operation remain separate facts."""

import unittest

from sw_bot.modules.dossiers.contracts import DossierSnapshot
from sw_bot.modules.dossiers.sealing_editing import set_sealing_operations


class SealingOperationInputTests(unittest.TestCase):
    def snapshot(self):
        return DossierSnapshot.from_dict(
            {
                "schema_version": 2,
                "profile": {"name": "Игрок"},
                "inventory": [
                    {
                        "key": str(index),
                        "name": "Кунай",
                        "quantity": "1",
                        "sealed_technique": {
                            "technique": {"name": "Вспышка", "rank": "C"},
                            "source_feature_key": "talent",
                        },
                    }
                    for index in range(2)
                ],
            }
        )

    def test_actual_operation_can_be_set_for_selected_payloads_without_replacing_talent(self):
        snapshot = self.snapshot()
        changed = set_sealing_operations(
            snapshot, ["inventory.0.sealed_technique.sealing_technique"], "Особая печать [B]"
        )
        self.assertEqual(changed.inventory[0]["sealed_technique"]["sealing_technique"]["name"], "Особая печать")
        self.assertEqual(changed.inventory[0]["sealed_technique"]["sealing_technique"]["rank"], "B")
        self.assertEqual(changed.inventory[0]["sealed_technique"]["source_feature_key"], "talent")
        self.assertIsNone(changed.inventory[1]["sealed_technique"]["sealing_technique"])
        self.assertIsNone(snapshot.inventory[0]["sealed_technique"]["sealing_technique"])

    def test_missing_rank_or_unrelated_path_cannot_initialize_the_operation(self):
        for path, text in [
            ("inventory.0.sealed_technique.sealing_technique", "Особые печати"),
            ("inventory.0.name", "Особая печать [B]"),
        ]:
            with self.subTest(path=path, text=text), self.assertRaises(ValueError):
                set_sealing_operations(self.snapshot(), [path], text)
