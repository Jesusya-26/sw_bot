import unittest

from sw_bot.modules.economy.effects import normalize_effects
from sw_bot.modules.workflow.contracts import normalize_post_url


class WorkflowContractTests(unittest.TestCase):
    def test_effects_reject_client_supplied_unknown_or_grant_actions(self):
        for effect in [
            {"kind": "wallet", "character_id": 1, "amount_ryo": True},
            {"kind": "technique", "character_id": 1, "action": "grant", "combat_technique_id": 2},
            {"kind": "stat", "character_id": 1, "stat_type_id": 2, "component": "bonus", "delta": "NaN"},
            {"kind": "wallet", "character_id": 1, "amount_ryo": 10, "owner_user_id": 999},
        ]:
            with self.subTest(effect=effect), self.assertRaises(ValueError):
                normalize_effects([effect])

    def test_effects_preserve_decimal_and_target_specific_class_acquisition(self):
        result = normalize_effects(
            [
                {"kind": "stat", "character_id": 1, "stat_type_id": 2, "component": "temporary", "delta": "1.125"},
                {"kind": "class", "character_id": 1, "class_id": 2, "action": "remove", "character_class_id": 9},
            ]
        )
        self.assertEqual("1.125", result[0]["delta"])
        self.assertEqual(9, result[1]["character_class_id"])
        with self.assertRaises(ValueError):
            normalize_effects([{"kind": "class", "character_id": 1, "class_id": 2, "action": "remove"}])

    def test_normalized_post_url_rejects_non_http_and_ignores_fragment(self):
        self.assertEqual("https://example.org/post?id=1", normalize_post_url(" HTTPS://Example.ORG/post?id=1#comment "))
        for url in ["javascript:alert(1)", "https://user:pass@host/x", "http:///broken"]:
            with self.subTest(url=url), self.assertRaises(ValueError):
                normalize_post_url(url)

    def test_empty_feature_update_and_duplicate_removal_are_invalid(self):
        with self.assertRaises(ValueError):
            normalize_effects([{"kind": "feature", "character_id": 1, "feature_id": 2, "action": "update"}])
        with self.assertRaises(ValueError):
            normalize_effects(
                [
                    {"kind": "class", "character_id": 1, "class_id": 2, "action": "remove", "character_class_id": 9},
                    {"kind": "class", "character_id": 1, "class_id": 2, "action": "remove", "character_class_id": 9},
                ]
            )
