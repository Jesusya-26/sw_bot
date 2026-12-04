"""Reviewed catalog decisions bind to exact source evidence and inventory definitions."""

import copy
import importlib
import unittest


class CatalogImportContractTests(unittest.TestCase):
    def setUp(self):
        try:
            self.contract = importlib.import_module("sw_bot.modules.catalogs.import_contract")
        except ModuleNotFoundError:
            self.fail("Catalog import contract is not implemented.")
        self.bundle = {
            "schema_version": 1,
            "sources": [{"url": "https://telegra.ph/test", "full_text": "original"}],
            "entries": [
                {
                    "code": "test",
                    "kind": "item_template",
                    "name": "Test",
                    "fields": {"weight": 1},
                    "attributes": {},
                    "issues": [],
                    "source": {"url": "https://telegra.ph/test"},
                }
            ],
        }

    def decisions(self):
        return {
            "schema_version": 1,
            "bundle_sha256": self.contract.bundle_digest(self.bundle),
            "reviewed": True,
            "entries": {"test": {"action": "create"}},
        }

    def test_changed_source_invalidates_reviewed_decisions(self):
        decisions = self.decisions()
        self.bundle["sources"][0]["full_text"] = "changed"
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.contract.validate_decisions(self.bundle, decisions)

    def test_missing_or_unreviewed_decisions_cannot_apply(self):
        for change in ({"reviewed": False}, {"entries": {}}, {"entries": {"test": {"action": "reuse"}}}):
            decisions = self.decisions()
            decisions.update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.contract.validate_decisions(self.bundle, decisions)

    def test_blocked_or_proposed_records_must_be_skipped(self):
        for change in (
            {"issues": [{"severity": "blocking"}]},
            {"attributes": {"weight_rule": {"basis": "proposed"}}},
            {"kind": "catalog_service"},
        ):
            self.bundle["entries"][0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.contract.validate_decisions(self.bundle, self.decisions())
            decisions = self.decisions()
            decisions["entries"]["test"] = {"action": "skip"}
            self.contract.validate_decisions(self.bundle, decisions)

    def test_valid_decisions_preserve_input_and_reject_unknown_actions(self):
        decisions = self.decisions()
        before = copy.deepcopy(decisions)
        self.contract.validate_decisions(self.bundle, decisions)
        self.assertEqual(before, decisions)
        decisions["entries"]["test"]["action"] = "overwrite"
        with self.assertRaises(ValueError):
            self.contract.validate_decisions(self.bundle, decisions)
