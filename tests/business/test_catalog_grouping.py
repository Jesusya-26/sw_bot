"""Compatible learned and sealed techniques share a catalog review choice."""

import unittest
from copy import deepcopy

from sw_bot.modules.catalogs.grouping import canonical_reference_metadata, group_references


def combat(path, **metadata):
    return {"path": path, "kind": "combat", "reference": "Огненный шар", "metadata": metadata}


class CatalogGroupingTests(unittest.TestCase):
    def test_learned_and_sealed_occurrences_merge_without_changing_source_facts(self):
        learned = combat(
            "techniques.0.name",
            rank="D",
            technique_type="ninjutsu",
            activation_chakra_cost="5",
            maintenance_chakra_cost=None,
            chakra_control_required="0",
            description="Описание изученной техники.",
        )
        sealed = combat(
            "inventory.0.sealed_technique.technique",
            rank="D",
            technique_type=None,
            description="Описание\n  изученной техники.",
        )
        rows = [sealed, learned]
        original = deepcopy(rows)

        groups = group_references(rows)

        self.assertEqual(len(groups), 1)
        self.assertEqual(set(groups[0]["paths"]), {learned["path"], sealed["path"]})
        self.assertEqual(groups[0]["metadata"], learned["metadata"])
        self.assertEqual(groups[0]["canonical_metadata"]["activation_chakra_cost"], "5")
        self.assertEqual(groups[0]["canonical_metadata"]["chakra_control_required"], "0")
        self.assertEqual(groups[0]["canonical_metadata"]["description"], learned["metadata"]["description"])
        self.assertEqual(rows, original)

    def test_known_rank_and_mechanic_conflicts_remain_separate(self):
        for field, first, second in (("rank", "D", "C"), ("activation_chakra_cost", "0", "5")):
            with self.subTest(field=field):
                rows = [combat("techniques.0.name", **{field: first}), combat("techniques.1.name", **{field: second})]
                self.assertEqual(len(group_references(rows)), 2)
                with self.assertRaises(ValueError):
                    canonical_reference_metadata(rows)

    def test_unknown_rank_does_not_choose_between_known_variants(self):
        rows = [
            combat("inventory.0.sealed_technique.technique", rank=None),
            combat("techniques.0.name", rank="D"),
            combat("techniques.1.name", rank="C"),
        ]
        for values in (rows, list(reversed(rows))):
            with self.subTest(order=[row["path"] for row in values]):
                self.assertEqual(len(group_references(values)), 3)

    def test_compatible_partial_facts_are_combined(self):
        rows = [combat("techniques.0.name", rank="D"), combat("inventory.0.sealed_technique.technique", rank=None)]
        rows[1]["metadata"]["activation_chakra_cost"] = "0"
        self.assertEqual(canonical_reference_metadata(rows), {"rank": "D", "activation_chakra_cost": "0"})
        self.assertEqual(len(group_references(rows)), 1)

    def test_equivalent_numeric_source_formats_do_not_split_a_technique(self):
        rows = [
            combat("techniques.0.name", activation_chakra_cost="5.0"),
            combat("techniques.1.name", activation_chakra_cost="5"),
        ]
        self.assertEqual(len(group_references(rows)), 1)

    def test_items_keep_exact_source_metadata_and_decisions_stay_separate(self):
        item = {"path": "inventory.0.name", "kind": "item", "reference": "Кулон", "metadata": {"weight": None}}
        known = {**deepcopy(item), "path": "inventory.1.name", "metadata": {"weight": "1"}}
        self.assertEqual(len(group_references([item, known])), 2)
        with self.assertRaises(ValueError):
            canonical_reference_metadata([item, known])
        first = combat("techniques.0.name", rank="D")
        second = {**combat("techniques.1.name", rank="D"), "resolution": {"existing_id": 1}}
        self.assertEqual(len(group_references([first, second])), 2)

    def test_canonical_metadata_rejects_mixed_catalogs_and_names(self):
        first = combat("techniques.0.name", rank="D")
        for other in ({**first, "kind": "social"}, {**first, "reference": "Иное название"}):
            with self.subTest(other=other), self.assertRaises(ValueError):
                canonical_reference_metadata([first, other])

    def test_author_group_uses_the_strictest_occurrence_requirement(self):
        optional = {
            "path": "inventory.0.modifications.0.author",
            "kind": "author",
            "reference": "Куби",
            "metadata": {"self_name": "Куби"},
            "allow_unlinked": True,
        }
        required = {
            **deepcopy(optional),
            "path": "inventory.1.sealed_technique.sealed_by",
            "metadata": {"self_name": "Куби", "requires_self": True},
            "allow_unlinked": False,
        }

        groups = group_references([optional, required])

        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["canonical_metadata"], {"self_name": "Куби", "requires_self": True})
        self.assertFalse(groups[0]["allow_unlinked"])
        self.assertEqual(groups[0]["metadata"], optional["metadata"])
        required["metadata"] = {"self_name": "Другой"}
        self.assertEqual(len(group_references([optional, required])), 2)
        with self.assertRaises(ValueError):
            canonical_reference_metadata([optional, required])

    def test_required_character_flag_survives_optional_author_occurrence(self):
        rows = [
            {"path": "first", "kind": "author", "reference": "Автор", "metadata": {"self_name": "Куби"}},
            {
                "path": "second",
                "kind": "author",
                "reference": "Автор",
                "metadata": {"self_name": "Куби", "requires_character": True},
            },
        ]
        self.assertTrue(canonical_reference_metadata(rows)["requires_character"])
        self.assertFalse(group_references(rows)[0]["allow_unlinked"])


if __name__ == "__main__":
    unittest.main()
