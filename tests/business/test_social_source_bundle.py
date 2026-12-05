"""Protect complete source-backed social descriptions and their evidence."""

import unittest
from pathlib import Path

from sw_bot.modules.catalogs.social_source_bundle import build_social_source_styles, load_social_source_bundle
from sw_bot.modules.catalogs.social_source_styles import SOCIAL_SOURCE_STYLES

ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless((ROOT / "data/catalogs/sources/manifest.json").is_file(), "requires local catalog source files")
class SocialSourceBundleTests(unittest.TestCase):
    def test_packaged_style_registry_cannot_drift_from_the_pinned_source(self):
        self.assertEqual(build_social_source_styles(ROOT), SOCIAL_SOURCE_STYLES)

    def test_style_runs_follow_pinned_inline_nodes_and_additional_conditions(self):
        styles = build_social_source_styles(ROOT)
        entries = {entry["name"]: entry for entry in load_social_source_bundle(ROOT)["entries"]}
        preparation = entries["Подготовка"]["fields"]["description"]
        ranges = styles["entries"]["подготовка"]["bold_spans"]
        emphasized = [preparation[start:end] for start, end in ranges]
        self.assertIn("две техники сразу", emphasized)
        self.assertIn("одну технику, требующую подготовки", emphasized)
        examples = entries["Взять на слабо"]["fields"]["description"]
        ranges = styles["entries"]["взять на слабо"]["bold_spans"]
        emphasized = [examples[start:end] for start, end in ranges]
        self.assertIn("Примеры условий для техники «Взять на слабо»:", emphasized)
        self.assertFalse(any("Не использовать СД" in text for text in emphasized))

    def test_all_techniques_retain_complete_source_rules_and_conditions(self):
        bundle = load_social_source_bundle(ROOT)
        self.assertEqual(len(bundle["entries"]), 26)
        entries = {entry["name"]: entry for entry in bundle["entries"]}
        self.assertIn("Харизма + Репутация", entries["Апелляция к авторитету"]["fields"]["description"])
        self.assertIn(
            "+1/10 от её количества к ОА и ОЗ до конца боя", entries["Апелляция к авторитету"]["fields"]["description"]
        )
        self.assertIn("• Не раскрывать ваше СД", entries["Взять на слабо"]["fields"]["description"])
        self.assertIn("Нельзя использовать после подготовки.", entries["Импровизация"]["fields"]["description"])
        self.assertEqual(entries["Взять на слабо"]["source"]["additional_fragments"][0]["node_path"], "23")
        for entry in bundle["entries"]:
            self.assertIn(entry["source"]["raw_text"], entry["fields"]["description"])
            self.assertIn("Подготовка:", entry["fields"]["description"])
            self.assertIn("Эффект:", entry["fields"]["description"])
            self.assertIn("Ограничения:", entry["fields"]["description"])

    def test_bundle_keeps_stable_source_identity_for_existing_origins(self):
        bundle = load_social_source_bundle(ROOT)
        self.assertEqual(bundle["sources"][0]["article_path"], "Socialnye-tehniki-08-25")
        self.assertEqual(
            bundle["sources"][0]["content_sha256"], "349f194f6046bf6e9c6012e8c251fa6e273861d6a94b2ed9b921a7dd8c2bfdb9"
        )
        first = bundle["entries"][0]
        self.assertEqual(first["name"], "Убеждение")
        self.assertEqual(first["source"]["node_path"], "7.0")
        self.assertTrue(first["code"].startswith("sw_"))
        self.assertEqual(first["aliases"], [])
