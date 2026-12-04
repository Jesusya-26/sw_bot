import json
import unittest
from decimal import Decimal
from pathlib import Path

from sw_bot.integrations.documents.extract import extract_text
from sw_bot.modules.dossiers.parser import parse_dossier


class SuppliedDossierTests(unittest.TestCase):
    def test_actual_two_character_docx_matches_explicit_fixture_values(self):
        fixture_path = Path(__file__).resolve().parents[1] / "fixtures" / "dossiers" / "kubi_beniko.json"
        fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
        source = Path(fixture["source_document"])
        if not source.is_file():
            self.skipTest("Optional original dossier document is unavailable")
        result = parse_dossier(extract_text(source.read_bytes(), source.name))
        self.assertEqual(len(result.candidates), 2)
        for candidate_index, (candidate, expected) in enumerate(
            zip(result.candidates, fixture["characters"], strict=True)
        ):
            with self.subTest(character=expected["name"]):
                self.assertEqual(candidate.profile["name"].casefold(), expected["name"].casefold())
                self.assertEqual(candidate.profile["age"], expected["age"])
                self.assertEqual(Decimal(candidate.profile["height_cm"]), Decimal(expected["height_cm"]))
                self.assertEqual(Decimal(candidate.profile["weight_kg"]), Decimal(expected["weight_kg"]))
                self.assertEqual(candidate.profile["rank"], expected["rank_code"])
                self.assertEqual(candidate.profile["village"], expected["village_code"])
                self.assertEqual(candidate.wallet_ryo, expected["wallet_ryo"])
                stats = {row["code"]: row for row in candidate.stats}
                self.assertEqual(set(stats), set(expected["stats"]))
                for code, components in expected["stats"].items():
                    self.assertEqual(Decimal(stats[code]["base"]), Decimal(components[0]))
                    if Decimal(components[1]):
                        self.assertEqual(Decimal(stats[code]["bonus"]), Decimal(components[1]))
                    self.assertIsNone(stats[code]["temporary"])
                self.assertEqual(
                    {row["name"] for row in candidate.techniques if row["kind"] == "social"},
                    set(expected["social_techniques"]),
                )
                self.assertEqual(candidate.battle_statistics["wins"], expected["battle_statistics"]["wins"])
                self.assertIsNone(candidate.battle_statistics["draws"])
                self.assertEqual(len(candidate.mission_statistics), 5)
                scroll = next(item for item in candidate.inventory if item["name"] == "Большой свиток")
                self.assertEqual(scroll["sealed_technique"]["technique"]["name"], "Присутствие Пустоты")
                self.assertFalse(any(item["name"].startswith("Техника «") for item in candidate.inventory))
                spear_index, spear = next(
                    (index, technique)
                    for index, technique in enumerate(candidate.techniques)
                    if technique["name"] == "Копье Бога Грома"
                )
                self.assertIsNone(spear["technique_type"])
                self.assertIsNone(spear["attack_speed"])
                self.assertIn("Скорость: быстрая.", spear["description"])
                self.assertTrue(
                    any(
                        issue.code == "unresolved_technique_speed"
                        and issue.path == f"candidates.{candidate_index}.techniques.{spear_index}.attack_speed"
                        and not issue.blocking
                        for issue in result.issues
                    )
                )
                self.assertTrue(any(item["modifications"] for item in candidate.inventory))
                for item in candidate.inventory:
                    self.assertIsNone(item["price_ryo"])
                    self.assertIsNone(item["weight"])


if __name__ == "__main__":
    unittest.main()
