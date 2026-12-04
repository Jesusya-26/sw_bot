"""Preparation preserves uncertain facts and never merges definitions by name."""

import copy
import unittest

from sw_bot.integrations.telegraph import ArticleSnapshot, SourceUnit
from sw_bot.modules.catalogs.preparation import build_preview, render_report


class CatalogPreparationTests(unittest.TestCase):
    def setUp(self):
        self.article = ArticleSnapshot(
            "Test-01-01",
            "https://telegra.ph/Test-01-01",
            "Test",
            "a" * 64,
            "b" * 64,
            "Rule\nItem — full source",
            {"0": "Rule", "1.0": "Item — full source", "2.0": "Price: 10"},
            (SourceUnit("1.0", ("Equipment",), "Item — full source"),),
        )
        self.annotations = {
            "schema_version": 1,
            "article_path": self.article.article_path,
            "content_sha256": self.article.content_sha256,
            "entries": [{"node_path": "1.0", "name": "Item", "fields": {"price_ryo": 10}}],
        }

    def preview(self, annotations=None, existing=None):
        return build_preview([self.article], [annotations or self.annotations], existing=existing)

    def test_missing_numbers_remain_unknown_and_sources_are_complete(self):
        result = self.preview()
        entry = result["entries"][0]
        self.assertNotIn("weight", entry["fields"])
        self.assertIn("weight", entry["unknown_fields"])
        self.assertEqual("Item — full source", entry["source"]["raw_text"])
        self.assertEqual("b" * 64, entry["source"]["content_sha256"])
        self.assertEqual("not_compared", entry["comparison"]["status"])

    def test_annotations_are_pinned_to_the_exact_source_content(self):
        self.annotations["content_sha256"] = "c" * 64
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.preview()

    def test_unannotated_entries_are_visible_and_blocked(self):
        self.annotations["entries"] = []
        result = self.preview()
        self.assertEqual(1, len(result["entries"]))
        self.assertIn("unannotated_source", [issue["code"] for issue in result["entries"][0]["issues"]])

    def test_variants_keep_shared_source_and_extra_price_evidence(self):
        first = self.annotations["entries"][0]
        first["name"] = "Wooden item"
        first["additional_node_paths"] = ["2.0"]
        second = copy.deepcopy(first)
        second["name"] = "Iron item"
        self.annotations["entries"].append(second)
        entries = self.preview()["entries"]
        self.assertEqual(2, len({entry["code"] for entry in entries}))
        self.assertEqual("Price: 10", entries[0]["source"]["additional_fragments"][0]["raw_text"])

    def test_name_match_is_never_an_automatic_reuse(self):
        original = self.preview()["entries"][0]
        existing = [{"kind": "item_template", "code": "another-source", "name": "ITEM", "fields": original["fields"]}]
        before = copy.deepcopy(existing)
        entry = self.preview(existing=existing)["entries"][0]
        self.assertEqual("name_match", entry["comparison"]["status"])
        self.assertEqual(existing, before)

    def test_exact_identity_is_unchanged_but_changed_fields_are_conflicts(self):
        original = self.preview()["entries"][0]
        self.assertEqual("unchanged", self.preview(existing=[original])["entries"][0]["comparison"]["status"])
        original["fields"]["price_ryo"] = 20
        self.assertEqual("conflict", self.preview(existing=[original])["entries"][0]["comparison"]["status"])

    def test_existing_alias_is_a_match_requiring_explicit_review(self):
        existing = [{"kind": "item_template", "code": "old", "name": "Canonical", "aliases": ["Item"]}]
        self.assertEqual("name_match", self.preview(existing=existing)["entries"][0]["comparison"]["status"])

    def test_same_code_with_changed_name_is_a_conflict(self):
        existing = self.preview()["entries"][0]
        existing["name"] = "Older name"
        self.assertEqual("conflict", self.preview(existing=[existing])["entries"][0]["comparison"]["status"])

    def test_unknown_fields_and_services_remain_reviewable_but_blocked(self):
        self.annotations["entries"][0]["fields"]["arbitrary_effect"] = 10
        entry = self.preview()["entries"][0]
        self.assertIn("unsupported_field", [issue["code"] for issue in entry["issues"]])
        self.annotations["entries"][0]["kind"] = "catalog_service"
        self.assertIn("unsupported_catalog_kind", [issue["code"] for issue in self.preview()["entries"][0]["issues"]])

    def test_repeated_preparation_is_deterministic(self):
        self.assertEqual(self.preview(), self.preview())

    def test_ambiguous_duplicate_names_are_not_silently_collapsed(self):
        second = copy.deepcopy(self.annotations["entries"][0])
        second["fields"]["price_ryo"] = 20
        self.annotations["entries"].append(second)
        with self.assertRaisesRegex(ValueError, "identity"):
            self.preview()

    def test_annotation_cannot_refer_to_a_missing_source_node(self):
        self.annotations["entries"][0]["node_path"] = "99.0"
        with self.assertRaisesRegex(ValueError, "node"):
            self.preview()

    def test_invalid_normalized_values_are_preserved_but_blocked(self):
        for field, value in (
            ("weight", -1),
            ("price_ryo", -100),
            ("price_ryo", True),
            ("pack_size", 0),
            ("category", "garbage"),
            ("is_stackable", "false"),
        ):
            with self.subTest(field=field, value=value):
                annotation = copy.deepcopy(self.annotations)
                annotation["entries"][0]["fields"][field] = value
                entry = self.preview(annotation)["entries"][0]
                self.assertTrue(
                    any(
                        issue["code"] == "invalid_field_value" and issue["severity"] == "blocking"
                        for issue in entry["issues"]
                    )
                )
                if field == "pack_size":
                    self.assertEqual(value, entry["attributes"]["source_offer"]["quantity"])
                else:
                    self.assertEqual(value, entry["fields"][field])

    def test_unspecified_sale_quantity_means_one_without_inventing_weight(self):
        entry = self.preview()["entries"][0]
        self.assertEqual("piece", entry["attributes"]["inventory_unit"])
        self.assertEqual(1, entry["attributes"]["source_offer"]["quantity"])
        self.assertTrue(entry["attributes"]["source_offer"]["quantity_was_unspecified"])
        self.assertEqual(10, entry["fields"]["price_ryo"])
        self.assertNotIn("weight", entry["fields"])
        self.assertNotIn("pack_size", entry["unknown_fields"])

    def test_normalization_preserves_source_offer_and_does_not_mutate_annotations(self):
        source = self.annotations["entries"][0]
        source["fields"].update(price_ryo=150, pack_size=5, weight=0.2)
        source["attributes"] = {"sale_unit": "pack", "uses": 8}
        before = copy.deepcopy(self.annotations)
        entry = self.preview()["entries"][0]
        self.assertEqual(before, self.annotations)
        self.assertEqual(30, entry["fields"]["price_ryo"])
        self.assertEqual(0.2, entry["fields"]["weight"])
        self.assertEqual(8, entry["attributes"]["uses"])
        self.assertEqual(150, entry["attributes"]["source_offer"]["price_ryo"])
        self.assertEqual("pack", entry["attributes"]["source_offer"]["notation"]["sale_unit"])
        self.assertNotIn("sale_unit", entry["attributes"])

    def test_source_length_overrides_legacy_offer_count(self):
        source = self.annotations["entries"][0]
        source["fields"].update(price_ryo=600, pack_size=1, weight=0.1)
        source["attributes"] = {"sale_unit_length_m": 10}
        entry = self.preview()["entries"][0]
        self.assertEqual(60, entry["fields"]["price_ryo"])
        self.assertEqual("metre", entry["attributes"]["inventory_unit"])
        self.assertEqual(10, entry["attributes"]["source_offer"]["quantity"])

    def test_fractional_price_is_not_rounded_or_silently_made_free(self):
        self.annotations["entries"][0]["fields"].update(price_ryo=1, pack_size=3)
        entry = self.preview()["entries"][0]
        self.assertIsNone(entry["fields"]["price_ryo"])
        self.assertEqual(1, entry["attributes"]["source_offer"]["price_ryo"])
        self.assertIn("fractional_unit_price", [issue["code"] for issue in entry["issues"]])

    def test_invalid_source_length_is_preserved_and_blocks_pricing(self):
        for quantity in (0, -1, True, "10"):
            with self.subTest(quantity=quantity):
                annotation = copy.deepcopy(self.annotations)
                annotation["entries"][0]["attributes"] = {"sale_unit_length_m": quantity}
                entry = self.preview(annotation)["entries"][0]
                self.assertIsNone(entry["fields"]["price_ryo"])
                self.assertIn("invalid_source_quantity", [issue["code"] for issue in entry["issues"]])
        for quantity in (float("nan"), float("inf")):
            annotation = copy.deepcopy(self.annotations)
            annotation["entries"][0]["attributes"] = {"sale_unit_length_m": quantity}
            with self.assertRaisesRegex(ValueError, "Nonfinite"):
                self.preview(annotation)

    def test_report_labels_individual_units_and_omits_packaging(self):
        report = render_report(self.preview())
        self.assertIn("Единица учёта", report)
        self.assertNotIn("Упаковка", report)

    def test_nonphysical_weight_is_not_reported_as_an_unknown(self):
        self.annotations["entries"][0]["kind"] = "catalog_service"
        report = render_report(self.preview())
        self.assertNotIn("| ? |", report)

    def test_unclassified_social_fields_are_visible_as_unknown(self):
        self.annotations["entries"][0].update(kind="social_technique", fields={})
        self.assertEqual(["category", "is_basic"], self.preview()["entries"][0]["unknown_fields"])
