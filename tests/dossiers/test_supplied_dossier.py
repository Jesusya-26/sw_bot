"""Synthetic multi-character dossier fixture stays independent of personal files."""

import json
import unittest
from decimal import Decimal
from pathlib import Path

from sw_bot.modules.dossiers.parser import parse_dossier


class SuppliedDossierTests(unittest.TestCase):
    def test_synthetic_two_character_dossier(self):
        fixture_path = Path(__file__).resolve().parents[1] / "fixtures" / "dossiers" / "synthetic_pair.json"
        fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
        result = parse_dossier(fixture["source_text"])

        self.assertEqual(len(result.candidates), 2)
        for candidate, expected in zip(result.candidates, fixture["characters"], strict=True):
            with self.subTest(character=expected["name"]):
                self.assertEqual(candidate.profile["name"], expected["name"])
                self.assertEqual(candidate.profile["age"], expected["age"])
                self.assertEqual(Decimal(candidate.profile["height_cm"]), Decimal(expected["height_cm"]))
                self.assertEqual(Decimal(candidate.profile["weight_kg"]), Decimal(expected["weight_kg"]))
                self.assertEqual(candidate.profile["rank"], expected["rank_code"])
                self.assertEqual(candidate.profile["village"], expected["village_code"])
                self.assertEqual(candidate.wallet_ryo, expected["wallet_ryo"])
                stats = {row["code"]: row for row in candidate.stats}
                self.assertEqual(Decimal(stats["chakra"]["base"]), Decimal(expected["chakra"]))
                self.assertEqual(candidate.battle_statistics["wins"], expected["wins"])


if __name__ == "__main__":
    unittest.main()
