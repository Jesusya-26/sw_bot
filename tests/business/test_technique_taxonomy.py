import unittest

import sqlalchemy as sa

from sw_bot.database.models import CombatTechnique
from sw_bot.interfaces.telegram.dossier_view import render_dossier_category
from sw_bot.interfaces.telegram.editor.fields import choices_for
from sw_bot.modules.catalogs.technique_taxonomy import normalize_subtype, normalize_type, validate_classification
from sw_bot.modules.dossiers.contracts import DossierSnapshot
from sw_bot.modules.dossiers.parser import parse_dossier
from tests.business.storage import SqlManager


class TechniqueTaxonomyTests(unittest.TestCase):
    def test_snapshot_preserves_specific_and_sealed_technique_classification(self):
        snapshot = DossierSnapshot.from_dict(
            {
                "schema_version": 2,
                "techniques": [
                    {
                        "kind": "combat",
                        "name": "Зондирование",
                        "technique_type": "special",
                        "technique_subtype": "sensory",
                    }
                ],
                "inventory": [
                    {
                        "key": "item-1",
                        "name": "Свиток",
                        "sealed_technique": {
                            "technique": {
                                "name": "Мистическая рука",
                                "technique_type": "special",
                                "technique_subtype": "medical",
                            }
                        },
                    }
                ],
            }
        )
        self.assertEqual(snapshot.to_dict()["techniques"][0]["technique_subtype"], "sensory")
        self.assertEqual(snapshot.inventory[0]["sealed_technique"]["technique"]["technique_subtype"], "medical")

    def test_mismatched_parent_or_social_subtype_is_rejected(self):
        for technique in (
            {"kind": "combat", "technique_type": "attack", "technique_subtype": "sensory"},
            {"kind": "combat", "technique_type": "support", "technique_subtype": "medical"},
            {"kind": "combat", "technique_subtype": "cloning"},
            {"kind": "social", "technique_type": "special", "technique_subtype": "medical"},
        ):
            with self.subTest(technique=technique), self.assertRaises(ValueError):
                DossierSnapshot.from_dict({"techniques": [{"name": "Техника", **technique}]})

    def test_legacy_parent_only_classification_remains_valid(self):
        for parent in ("attack", "defense", "support", "special", None):
            snapshot = DossierSnapshot.from_dict(
                {"techniques": [{"kind": "combat", "name": "Техника", "technique_type": parent}]}
            )
            self.assertEqual(snapshot.techniques[0]["technique_type"], parent)

    def test_parser_reads_explicit_type_and_subtype_without_guessing_from_name(self):
        parsed = parse_dossier(
            "ИМЯ: Тест\nБоевые техники:\n"
            "• Зондирование [D] — Тип: Специальная вспомогательная; Подтип: Сенсорика.\n"
            "• Водяной клон [C] — Описание без классификации."
        ).candidates[0]
        self.assertEqual(parsed.techniques[0]["technique_type"], "special")
        self.assertEqual(parsed.techniques[0]["technique_subtype"], "sensory")
        self.assertIsNone(parsed.techniques[1]["technique_type"])

    def test_dossier_displays_parent_with_inline_specific_kind(self):
        text = render_dossier_category(
            "combat",
            {
                "techniques": [
                    {
                        "kind": "combat",
                        "name": "Зондирование",
                        "technique_type": "special",
                        "technique_subtype": "sensory",
                    }
                ]
            },
        )
        self.assertIn("Вид: Специальная вспомогательная (Сенсорика)\n", text)
        self.assertNotIn("special", text)
        self.assertNotIn("Особая", text)

    def test_source_headings_are_accepted_and_editor_limits_subtypes_to_current_parent(self):
        for label, subtype, parent in (
            ("Клонирование", "cloning", "support"),
            ("Режимы", "mode", "support"),
            ("Сокрытие", "concealment", "support"),
            ("Приемы", "maneuver", "support"),
            ("Призыв", "summon", "support"),
            ("Гендзюцу", "genjutsu", "support"),
            ("Изменение ландшафта", "terrain", "support"),
            ("Техники кукловода", "puppetry", "special"),
            ("Сенсорика", "sensory", "special"),
            ("Лечение", "medical", "special"),
            ("Ремесло", "craft", "special"),
            ("Запечатывание", "sealing", "special"),
        ):
            with self.subTest(label=label):
                self.assertEqual(normalize_subtype(label), subtype)
                validate_classification(parent, subtype)
        self.assertEqual(normalize_type(" Специальная вспомогательная "), "special")
        self.assertEqual(normalize_type("Особая"), "special")
        snapshot = DossierSnapshot.from_dict(
            {"techniques": [{"kind": "combat", "name": "Техника", "technique_type": "special"}]}
        )
        offered = dict(choices_for(snapshot, "techniques.0.technique_subtype"))
        self.assertEqual(set(offered.values()), {"puppetry", "sensory", "medical", "craft", "sealing"})
        self.assertNotIn("cloning", offered.values())

    def test_persisted_classification_rejects_cross_parent_and_missing_parent(self):
        manager = SqlManager()
        self.addCleanup(manager.engine.dispose)
        with manager.engine.begin() as connection:
            connection.execute(
                sa.insert(CombatTechnique).values(name="Сенсор", technique_type="special", technique_subtype="sensory")
            )
            connection.execute(sa.insert(CombatTechnique).values(name="Старая", technique_type="support"))
        for parent, subtype in (
            ("attack", "sensory"),
            ("support", "medical"),
            (None, "cloning"),
            ("special", "unknown"),
        ):
            with self.subTest(parent=parent, subtype=subtype), self.assertRaises(sa.exc.IntegrityError):
                with manager.engine.begin() as connection:
                    connection.execute(
                        sa.insert(CombatTechnique).values(
                            name="Недопустимая", technique_type=parent, technique_subtype=subtype
                        )
                    )

    def test_attack_and_defense_subtypes_are_scoped_to_their_parent(self):
        attack = (
            "attack_strike",
            "attack_spear",
            "attack_tempering",
            "attack_projectile",
            "attack_multiple_projectiles",
            "attack_stream",
            "attack_gust",
            "attack_field",
            "attack_throwing",
            "attack_hound",
            "attack_lasso",
        )
        defense = ("defense_tempering", "defense_wall", "defense_dome", "defense_half_dome")
        for parent, subtypes in (("attack", attack), ("defense", defense)):
            snapshot = DossierSnapshot.from_dict(
                {"techniques": [{"kind": "combat", "name": "Техника", "technique_type": parent}]}
            )
            offered = set(dict(choices_for(snapshot, "techniques.0.technique_subtype")).values())
            self.assertTrue(set(subtypes) <= offered)
            for subtype in subtypes:
                with self.subTest(parent=parent, subtype=subtype):
                    validate_classification(parent, subtype)
                    with self.assertRaises(ValueError):
                        validate_classification("defense" if parent == "attack" else "attack", subtype)
        self.assertEqual(normalize_subtype("Закалка", "attack"), "attack_tempering")
        self.assertEqual(normalize_subtype("Закалка", "defense"), "defense_tempering")
        self.assertEqual(normalize_subtype("Закалка"), "закалка")


if __name__ == "__main__":
    unittest.main()
