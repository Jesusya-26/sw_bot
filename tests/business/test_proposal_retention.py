"""Edits cannot leave stale rich facts on another occurrence of one proposed technique."""

import unittest
from copy import deepcopy

from sw_bot.modules.catalogs.references import import_references
from sw_bot.modules.catalogs.review_retention import retain_resolutions
from sw_bot.modules.dossiers.contracts import DossierSnapshot


def proposal_snapshot(ranks=("C",)):
    return DossierSnapshot.from_dict(
        {
            "schema_version": 2,
            "profile": {"name": "Owner"},
            "techniques": [
                {
                    "kind": "combat",
                    "name": "Spark",
                    "rank": rank,
                    "chakra_control_required": "3",
                    "description": "Original description.",
                }
                for rank in ranks
            ],
            "inventory": [
                {
                    "key": str(index),
                    "name": "Scroll",
                    "sealed_technique": {"technique": {"name": "Spark", "rank": rank}},
                }
                for index, rank in enumerate(ranks)
            ],
        }
    ).to_dict()


def proposed_resolutions(snapshot, *, shared_facts=True):
    references = {path: metadata for path, _, _, metadata in import_references(snapshot)}
    resolutions = {}
    for index, _ in enumerate(snapshot["techniques"]):
        learned = f"techniques.{index}.name"
        sealed = f"inventory.{index}.sealed_technique.technique"
        choice = {"create_new": True, "metadata": deepcopy(references[learned]) if shared_facts else {}}
        resolutions.update(
            {learned: deepcopy(choice), sealed: deepcopy(choice), f"inventory.{index}.name": {"existing_id": 9}}
        )
    return resolutions


class ProposalRetentionTests(unittest.TestCase):
    def test_control_requirement_correction_invalidates_all_occurrences_of_shared_proposal(self):
        before = proposal_snapshot()
        choices = proposed_resolutions(before)
        after = deepcopy(before)
        after["techniques"][0]["chakra_control_required"] = "4"

        self.assertEqual(retain_resolutions(before, after, choices), {"inventory.0.name": {"existing_id": 9}})

    def test_description_correction_invalidates_shared_rich_proposal(self):
        before = proposal_snapshot()
        after = deepcopy(before)
        after["techniques"][0]["description"] = "Corrected description."

        self.assertEqual(
            retain_resolutions(before, after, proposed_resolutions(before)),
            {"inventory.0.name": {"existing_id": 9}},
        )

    def test_removed_contributing_technique_invalidates_its_remaining_proposal(self):
        before = proposal_snapshot()
        after = deepcopy(before)
        after["techniques"] = []

        self.assertEqual(
            retain_resolutions(before, after, proposed_resolutions(before)),
            {"inventory.0.name": {"existing_id": 9}},
        )

    def test_separate_rank_variant_keeps_its_proposal_when_another_changes(self):
        before = proposal_snapshot(("C", "B"))
        choices = proposed_resolutions(before)
        after = deepcopy(before)
        after["techniques"][0]["chakra_control_required"] = "4"
        retained = {
            path: choice
            for path, choice in choices.items()
            if path
            not in {
                "techniques.0.name",
                "inventory.0.sealed_technique.technique",
            }
        }

        self.assertEqual(retain_resolutions(before, after, choices), retained)

    def test_equal_legacy_choices_do_not_merge_different_effective_ranks(self):
        before = proposal_snapshot(("C", "B"))
        choices = proposed_resolutions(before, shared_facts=False)
        after = deepcopy(before)
        after["techniques"][0]["chakra_control_required"] = "4"
        # Legacy empty proposal metadata does not unify learned and sealed rows
        # with different source facts; only the changed learned row is invalid.
        retained = {path: choice for path, choice in choices.items() if path != "techniques.0.name"}

        self.assertEqual(retain_resolutions(before, after, choices), retained)

    def test_unrelated_profile_edit_keeps_group_and_returns_independent_choices(self):
        before = proposal_snapshot()
        choices = proposed_resolutions(before)
        original = deepcopy(choices)
        after = deepcopy(before)
        after["profile"]["height_cm"] = "170"

        retained = retain_resolutions(before, after, choices)

        self.assertEqual(retained, choices)
        retained["inventory.0.sealed_technique.technique"]["metadata"]["activation_chakra_cost"] = "99"
        self.assertEqual(choices, original)


if __name__ == "__main__":
    unittest.main()
