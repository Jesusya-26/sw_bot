"""Combat costs follow rank and explicit upkeep rules across dossier inputs."""

import unittest

from sw_bot.interfaces.telegram.dossier_view import render_dossier_category
from sw_bot.interfaces.telegram.editor.fields import choices_for
from sw_bot.modules.catalogs.technique_rules import explicit_attack_speed, normalize_combat_values
from sw_bot.modules.catalogs.technique_views import linked_combat_view
from sw_bot.modules.dossiers.contracts import DossierSnapshot
from sw_bot.modules.dossiers.editing import editable_fields, set_field
from sw_bot.modules.dossiers.parser import parse_dossier


class CombatTechniqueRuleTests(unittest.TestCase):
    def test_explicit_speed_reader_requires_a_recognized_field_without_conflicting_values(self):
        for label, speed in (
            ("Низкая", "low"),
            ("Средняя", "medium"),
            ("Быстрая", "fast"),
            ("Супербыстрая", "superfast"),
        ):
            with self.subTest(speed=speed):
                self.assertEqual(speed, explicit_attack_speed(f"Описание. Скорость: {label}."))
        for description in (
            "Быстрая техника перемещения.",
            "Скорость передвижения: быстрая.",
            "Скорость: 10 метров за ход.",
            "Скорость: быстрая.\nСкорость: средняя.",
            None,
        ):
            with self.subTest(description=description):
                self.assertIsNone(explicit_attack_speed(description))

    def test_snapshot_derives_activation_from_rank_instead_of_supplied_cost(self):
        for rank, expected in (("E", "5"), ("D", "7"), ("C", "8"), ("B", "10"), ("A", "15"), ("S", "20")):
            with self.subTest(rank=rank):
                technique = DossierSnapshot.from_dict(
                    {"techniques": [{"kind": "combat", "name": "Техника", "rank": rank, "activation_chakra_cost": 99}]}
                ).techniques[0]
                self.assertEqual(expected, technique["activation_chakra_cost"])
                self.assertIsNone(technique["maintenance_chakra_cost"])

    def test_snapshot_enables_rounded_up_upkeep_only_for_automatic_subtypes(self):
        for parent, subtype, expected in (
            ("support", "mode", "4"),
            ("support", "concealment", "4"),
            ("special", "sensory", "4"),
            ("support", "cloning", None),
            ("support", "genjutsu", None),
            ("special", "medical", None),
        ):
            with self.subTest(subtype=subtype):
                technique = DossierSnapshot.from_dict(
                    {
                        "techniques": [
                            {
                                "kind": "combat",
                                "name": "Техника",
                                "rank": "D",
                                "technique_type": parent,
                                "technique_subtype": subtype,
                            }
                        ]
                    }
                ).techniques[0]
                self.assertEqual(expected, technique["maintenance_chakra_cost"])

    def test_parser_derives_costs_after_reading_explicit_classification(self):
        technique = (
            parse_dossier(
                "ИМЯ: Тест\nБоевые техники:\n• Зондирование [A] — "
                "Тип: Специальная вспомогательная; Подтип: Сенсорика; Активация: 90; Поддержание: 2."
            )
            .candidates[0]
            .techniques[0]
        )
        self.assertEqual("15", technique["activation_chakra_cost"])
        self.assertEqual("2", technique["maintenance_chakra_cost"])

    def test_individual_upkeep_is_opt_in_and_automatic_upkeep_does_not_persist_it(self):
        automatic = normalize_combat_values({"rank": "E", "technique_type": "support", "technique_subtype": "mode"})
        self.assertEqual(3, automatic["maintenance_chakra_cost"])
        self.assertFalse(automatic["maintenance_enabled"])
        ordinary = normalize_combat_values({**automatic, "technique_subtype": "cloning"})
        self.assertIsNone(ordinary["maintenance_chakra_cost"])
        enabled = normalize_combat_values({**ordinary, "maintenance_enabled": True})
        self.assertEqual(3, enabled["maintenance_chakra_cost"])
        self.assertEqual(10, normalize_combat_values({**enabled, "rank": "S"})["maintenance_chakra_cost"])
        self.assertIsNone(normalize_combat_values({**enabled, "rank": None})["activation_chakra_cost"])
        self.assertIsNone(normalize_combat_values({**enabled, "rank": None})["maintenance_chakra_cost"])

    def test_parser_preserves_individual_upkeep_and_optional_attack_speed(self):
        techniques = (
            parse_dossier(
                "ИМЯ: Тест\nБоевые техники:\n"
                "• Волна [D] — Тип: Атакующая; Скорость: Супербыстрая; Поддержание: да.\n"
                "• Барьер [D] — Тип: Защитная; Поддержание: нет."
            )
            .candidates[0]
            .techniques
        )
        self.assertEqual("superfast", techniques[0]["attack_speed"])
        self.assertTrue(techniques[0]["maintenance_enabled"])
        self.assertEqual("4", techniques[0]["maintenance_chakra_cost"])
        self.assertFalse(techniques[1]["maintenance_enabled"])
        self.assertIsNone(techniques[1]["attack_speed"])
        self.assertIsNone(techniques[1]["maintenance_chakra_cost"])

    def test_parser_preserves_unclassified_speed_for_review_without_inventing_type(self):
        for description in (
            "При попадании игнорирует броню. Скорость: быстрая.",
            "Тип: Вспомогательная; Скорость: быстрая.",
            "Тип: Атакующая; Скорость: 10 метров за ход.",
        ):
            with self.subTest(description=description):
                try:
                    parsed = parse_dossier(f"ИМЯ: Тест\nБоевые техники:\n• Копье Бога Грома [A] — {description}")
                except ValueError as exc:
                    self.fail(f"An unresolved source speed prevented importing the dossier: {exc}")
                technique = parsed.candidates[0].techniques[0]
                self.assertEqual(description, technique["description"])
                self.assertIsNone(technique["attack_speed"])
                self.assertTrue(any(issue.code == "unresolved_technique_speed" for issue in parsed.issues))
        self.assertIsNone(
            parse_dossier("ИМЯ: Тест\nБоевые техники:\n• Копье [A] — Скорость: быстрая.")
            .candidates[0]
            .techniques[0]["technique_type"]
        )

    def test_parser_reads_speed_before_an_explicit_type_on_a_continuation_line(self):
        parsed = parse_dossier("ИМЯ: Тест\nБоевые техники:\n• Копье [A] — Скорость: быстрая.\nТип: Атакующая.")
        self.assertEqual("fast", parsed.candidates[0].techniques[0]["attack_speed"])
        self.assertFalse(any(issue.code == "unresolved_technique_speed" for issue in parsed.issues))

    def test_attack_speed_is_optional_and_rejected_for_other_types(self):
        for speed in ("low", "medium", "fast", "superfast"):
            with self.subTest(speed=speed):
                self.assertEqual(
                    speed, normalize_combat_values({"technique_type": "attack", "attack_speed": speed})["attack_speed"]
                )
        for value in ("slow", 1, True):
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize_combat_values({"technique_type": "attack", "attack_speed": value})
        for kind in ("defense", "support", "special", None):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                normalize_combat_values({"technique_type": kind, "attack_speed": "fast"})
        for value in ("yes", 1):
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize_combat_values({"maintenance_enabled": value})

    def test_dossier_editor_offers_speed_and_upkeep_but_protects_derived_costs(self):
        snapshot = DossierSnapshot.from_dict(
            {"techniques": [{"kind": "combat", "name": "Волна", "rank": "D", "technique_type": "attack"}]}
        )
        paths = {field.path for field in editable_fields(snapshot)}
        self.assertNotIn("techniques.0.activation_chakra_cost", paths)
        self.assertIn("techniques.0.maintenance_chakra_cost", paths)
        offered = dict(choices_for(snapshot, "techniques.0.attack_speed"))
        self.assertEqual({"low", "medium", "fast", "superfast"}, set(offered.values()))
        edited = set_field(snapshot, "techniques.0.maintenance_enabled", "да")
        edited = set_field(edited, "techniques.0.attack_speed", "Быстрая")
        self.assertEqual("4", edited.techniques[0]["maintenance_chakra_cost"])
        self.assertEqual("fast", edited.techniques[0]["attack_speed"])
        edited = set_field(edited, "techniques.0.rank", "A")
        self.assertEqual("15", edited.techniques[0]["activation_chakra_cost"])
        self.assertEqual("8", edited.techniques[0]["maintenance_chakra_cost"])
        edited = set_field(edited, "techniques.0.maintenance_enabled", "нет")
        self.assertIsNone(edited.techniques[0]["maintenance_chakra_cost"])

    def test_linked_catalog_projection_and_card_show_derived_costs_and_speed(self):
        view = linked_combat_view(
            {
                "name": "Волна",
                "rank": "D",
                "technique_type": "attack",
                "attack_speed": "fast",
                "maintenance_enabled": True,
                "activation_chakra_cost": 99,
                "maintenance_chakra_cost": 1,
            }
        )
        self.assertEqual(7, view["catalog_entry"]["activation_chakra_cost"])
        self.assertEqual(4, view["catalog_entry"]["maintenance_chakra_cost"])
        self.assertEqual("fast", view["catalog_entry"]["attack_speed"])
        text = render_dossier_category("combat", {"techniques": {"combat": [view]}})
        self.assertIn("Скорость: Быстрая", text)
        self.assertIn("активация — 7; поддержание — 4", text)
        no_speed = render_dossier_category(
            "combat", {"techniques": [{"kind": "combat", "name": "Барьер", "rank": "E", "technique_type": "defense"}]}
        )
        self.assertNotIn("Скорость:", no_speed)

    def test_default_combat_upkeep_does_not_block_changing_kind_to_social(self):
        snapshot = DossierSnapshot.from_dict({"techniques": [{"kind": "combat", "name": "Техника", "rank": "D"}]})
        try:
            edited = set_field(snapshot, "techniques.0.kind", "social")
        except ValueError as exc:
            self.fail(f"An inactive combat flag blocked a kind correction: {exc}")
        self.assertEqual("social", edited.techniques[0]["kind"])
        self.assertIsNone(edited.techniques[0]["maintenance_enabled"])


if __name__ == "__main__":
    unittest.main()
