"""New item definitions require explicit mechanics and a trusted private owner."""

import unittest

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.modules.catalogs.item_proposals import normalize_proposal


class ItemProposalTests(unittest.TestCase):
    def complete(self, **changes):
        return {
            "catalog_kind": "special_order",
            "name": "Фонарь",
            "description": "Светит.",
            "category": "tool",
            "weight": "1",
            "is_wearable": False,
            "is_container": False,
            **changes,
        }

    def test_old_two_flag_proposal_requires_full_review(self):
        with self.assertRaises(ApplicationValidationError):
            normalize_proposal({"is_container": False, "is_wearable": True}, owner_user_id=17)

    def test_unique_owner_is_derived_and_cannot_be_supplied(self):
        definition = normalize_proposal(self.complete(catalog_kind="unique"), owner_user_id=17)
        self.assertEqual(definition["fields"]["owner_user_id"], 17)
        with self.assertRaises(ApplicationValidationError):
            normalize_proposal(self.complete(catalog_kind="unique", owner_user_id=19), owner_user_id=17)

    def test_special_order_is_public_and_unknown_price_stays_null(self):
        fields = normalize_proposal(self.complete(), owner_user_id=17)["fields"]
        self.assertIsNone(fields["owner_user_id"])
        self.assertIsNone(fields["price_ryo"])

    def test_container_requires_capacity_and_storage_rules(self):
        with self.assertRaises(ApplicationValidationError):
            normalize_proposal(self.complete(is_container=True), owner_user_id=17)
        result = normalize_proposal(
            self.complete(is_container=True, capacity="30", container_profile={"storage_kind": "physical"}),
            owner_user_id=17,
        )
        self.assertEqual(result["container_profile"]["capacity_unit"], "weight")
