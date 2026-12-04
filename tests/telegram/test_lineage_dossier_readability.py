"""Keep inherited rules readable without exposing source archive metadata."""

import unittest

from sw_bot.interfaces.telegram.dossier_view import render_dossier_category


class LineageDossierReadabilityTests(unittest.TestCase):
    def test_features_have_named_groups_and_keep_the_complete_clan_rule(self):
        description = "Первое правило.\n\nУсловие применения: только после обучения.\nВторое правило."
        text = render_dossier_category(
            "features",
            {
                "features": [
                    {"name": "Дар", "feature_type": "unique_talent", "description": "Личный талант."},
                    {"name": "Шрам", "feature_type": "injury", "description": "Последствие ранения."},
                    {
                        "name": "Способности клана «Учиха»",
                        "feature_type": "clan",
                        "inherited": True,
                        "origin_kind": "clan",
                        "description": description,
                    },
                ]
            },
        )
        self.assertEqual(text.splitlines()[0], "📋 Особенности")
        for heading in ("Уникальные таланты:", "Травмы:", "Клановые особенности:"):
            self.assertIn(heading, text)
        self.assertIn(description, text)

    def test_inherited_rules_do_not_append_internal_source_url(self):
        text = render_dossier_category(
            "features",
            {
                "features": [
                    {
                        "name": "Способности клана «Учиха»",
                        "description": "Доступен Шаринган.",
                        "inherited": True,
                        "source_url": "https://telegra.ph/source",
                        "source_sha256": "a" * 64,
                    }
                ]
            },
        )
        self.assertIn("Доступен Шаринган.", text)
        self.assertNotIn("https://", text)
        self.assertNotIn("Источник:", text)
        self.assertNotIn("a" * 64, text)
