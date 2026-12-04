"""Keep improved genomes separate from basic elements and retain literal stages."""

import unittest

from sw_bot.interfaces.telegram.dossier_view import render_dossier_category
from sw_bot.interfaces.telegram.editor.fields import COLLECTIONS
from sw_bot.modules.catalogs.references import import_references
from sw_bot.modules.dossiers.contracts import DossierSnapshot
from sw_bot.modules.dossiers.editing import editable_fields, set_field
from sw_bot.modules.dossiers.parser import parse_dossier


class GenomeSnapshotTests(unittest.TestCase):
    def test_parser_keeps_genome_stage_separate_from_basic_elements(self):
        snapshot = parse_dossier("ИМЯ: Тест\nСтихии: Катон, Суитон\nУлучшенный геном: Шаринган (2 томоэ)").candidates[0]
        self.assertEqual(("Катон", "Суитон"), snapshot.elements)
        self.assertEqual(({"name": "Шаринган", "stage": "2 томоэ"},), snapshot.genomes)
        references = list(import_references(snapshot.to_dict()))
        self.assertIn(("genomes.0.name", "element", "Шаринган", {"kind": "kekkei_genkai"}), references)

    def test_empty_genome_is_recognized_without_guessing_a_starting_stage(self):
        for empty in ("", "—", "нет", "отсутствует"):
            with self.subTest(empty=empty):
                result = parse_dossier("ИМЯ: Тест\nУлучшенный геном: " + empty)
                self.assertEqual((), result.candidates[0].genomes)
                self.assertFalse(result.candidates[0].unrecognized_blocks)
        snapshot = parse_dossier("ИМЯ: Тест\nУлучшенный геном: Бьякуган").candidates[0]
        self.assertIsNone(snapshot.genomes[0]["stage"])

    def test_stage_and_parenthetical_genome_names_survive_edit_and_round_trip(self):
        snapshot = parse_dossier("ИМЯ: Тест\nУлучшенный геном: Хьетон (Лёд); Бьякуган [rank_3]").candidates[0]
        self.assertEqual("Хьетон (Лёд)", snapshot.genomes[0]["name"])
        self.assertEqual("rank_3", snapshot.genomes[1]["stage"])
        self.assertEqual(snapshot, DossierSnapshot.from_dict(snapshot.to_dict()))
        self.assertIn("genomes.1.stage", {field.path for field in editable_fields(snapshot)})
        self.assertEqual("rank_4", set_field(snapshot, "genomes.1.stage", "rank_4").genomes[1]["stage"])
        self.assertIn(("genomes", "Улучшенный геном", ("name", "stage")), COLLECTIONS)

    def test_overview_always_has_genome_field_and_displays_stage(self):
        empty = render_dossier_category("overview", {"development": {"elements": []}})
        self.assertIn("Улучшенный геном: —", empty)
        text = render_dossier_category(
            "overview", {"development": {"elements": ["Катон"], "genomes": [{"name": "Шаринган", "stage": "2 томоэ"}]}}
        )
        self.assertIn("Улучшенный геном: Шаринган (2 томоэ)", text)
        self.assertIn("Стихии: Катон", text)
        legacy = render_dossier_category(
            "overview", {"development": {"elements": [{"name": "Мокутон", "kind": "kekkei_genkai"}]}}
        )
        self.assertIn("Улучшенный геном: Мокутон", legacy)
        self.assertNotIn("Стихии: Мокутон", legacy)
