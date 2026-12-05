"""Verify source coverage and confirmed business facts in the actual review bundle."""

import hashlib
import json
import unittest
from pathlib import Path

import sqlalchemy as sa

from sw_bot.database import models
from sw_bot.integrations.telegraph import load_article
from sw_bot.modules.catalogs.preparation import build_preview
from sw_bot.modules.inventory.loads import annotate_inventory_usage

ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless((ROOT / "data/catalogs/sources/manifest.json").is_file(), "requires local catalog source files")
class PreparedCatalogDataTests(unittest.TestCase):
    def test_launcher_capacity_counts_full_ammunition_weight(self):
        entry = self.entries["Пусковой механизм"]
        items = [
            {
                "key": "launcher",
                "quantity": 1,
                "weight": entry["fields"]["weight"],
                "capacity": entry["fields"]["capacity"],
                "container_profile": entry["container_profile"],
            },
            {"key": "senbon", "parent_key": "launcher", "quantity": 50, "weight": "0.1", "projectiles_per_unit": "0.1"},
            {"key": "explosive", "parent_key": "launcher", "quantity": 2, "weight": 2, "projectiles_per_unit": 1},
            {"key": "kunai", "parent_key": "launcher", "quantity": 1, "weight": 1, "projectiles_per_unit": 1},
        ]
        annotate_inventory_usage(items)
        channel = items[0]["usage"]["channels"][0]
        self.assertEqual(channel["unit"], "weight")
        self.assertEqual(channel["used"], 10)
        self.assertEqual(channel["capacity"], 10)

    @classmethod
    def setUpClass(cls):
        cls.articles = [
            load_article(path)
            for path in sorted((ROOT / "data/catalogs/sources").glob("*.json"))
            if path.name != "manifest.json"
        ]
        cls.annotations = [
            json.loads(path.read_text(encoding="utf-8"))
            for path in sorted((ROOT / "data/catalogs/annotations").glob("*.json"))
        ]
        cls.preview = build_preview(cls.articles, cls.annotations)
        cls.entries = {entry["name"]: entry for entry in cls.preview["entries"]}

    def test_every_source_unit_is_accounted_for_and_raw_evidence_is_preserved(self):
        expected = {"Oruzhejnaya-08-29": 69, "Arsenal-08-29-3": 23, "Socialnye-tehniki-08-25": 26}
        self.assertEqual(
            expected, {source["article_path"]: source["source_unit_count"] for source in self.preview["sources"]}
        )
        for source in self.preview["sources"]:
            self.assertEqual(source["source_unit_count"], source["annotated_unit_count"])
        for entry in self.preview["entries"]:
            source = entry["source"]
            self.assertEqual(hashlib.sha256(source["raw_text"].encode()).hexdigest(), source["raw_text_sha256"])
            self.assertIn(source["raw_text"], entry["fields"]["description"])
            for fragment in source["additional_fragments"]:
                self.assertIn(fragment["raw_text"], entry["fields"]["description"])

    def test_source_manifest_and_complete_text_copies_match_snapshots(self):
        manifest = json.loads((ROOT / "data/catalogs/sources/manifest.json").read_text(encoding="utf-8"))
        for source in manifest["sources"]:
            article = next(article for article in self.articles if article.article_path == source["article_path"])
            self.assertEqual(source["raw_sha256"], article.raw_sha256)
            self.assertEqual(source["content_sha256"], article.content_sha256)
            self.assertEqual(
                article.full_text, (ROOT / "data/catalogs/sources" / source["text_file"]).read_text(encoding="utf-8")
            )

    def test_social_definitions_and_nonphysical_services_are_not_confused(self):
        self.assertEqual(
            {"item_template": 95, "catalog_service": 3, "social_technique": 26}, self.preview["summary"]["kinds"]
        )
        social = [entry for entry in self.preview["entries"] if entry["kind"] == "social_technique"]
        self.assertEqual(4, sum(entry["fields"]["is_basic"] for entry in social))
        for entry in self.preview["entries"]:
            if entry["kind"] == "catalog_service":
                self.assertTrue(
                    any(
                        issue["code"] == "unsupported_catalog_kind" and issue["severity"] == "blocking"
                        for issue in entry["issues"]
                    )
                )

    def test_explicit_aerodynamic_price_confirmation_is_per_projectile(self):
        for name in ("Аэродинамический сюрикен", "Аэродинамический кунай"):
            entry = self.entries[name]
            self.assertEqual(60, entry["fields"]["price_ryo"])
            self.assertNotIn("pack_size", entry["fields"])
            self.assertEqual("piece", entry["attributes"]["inventory_unit"])
            self.assertNotIn("ambiguous_variant_price", [issue["code"] for issue in entry["issues"]])

    def test_aerodynamic_projectiles_each_use_one_launcher_capacity_unit(self):
        for name in ("Аэродинамический сюрикен", "Аэродинамический кунай"):
            with self.subTest(name=name):
                self.assertEqual(1, self.entries[name]["fields"].get("projectiles_per_unit"))

    def test_individual_spikes_preserve_the_five_piece_installation(self):
        spikes = self.entries["Шипы"]
        self.assertNotIn("pack_size", spikes["fields"])
        self.assertEqual(100, spikes["fields"]["price_ryo"])
        self.assertEqual(2, spikes["fields"]["weight"])
        self.assertEqual(500, spikes["attributes"]["source_offer"]["price_ryo"])
        self.assertEqual(5, spikes["attributes"]["source_offer"]["quantity"])
        self.assertEqual(5, spikes["puppet_component_profile"]["units_per_installation"])
        self.assertEqual(1, spikes["puppet_component_profile"]["slot_cost"])
        wood = self.entries["Прочное дерево"]
        self.assertIn("Укреплённый деревянный корпус", wood["aliases"])

    def test_backpacks_have_ten_units_of_own_weight_and_physical_storage_capacity(self):
        for name, capacity in (("Рюкзак", 30), ("Большой рюкзак", 50)):
            entry = self.entries[name]
            self.assertEqual(10, entry["fields"]["weight"])
            self.assertEqual(capacity, entry["fields"]["capacity"])
            self.assertTrue(entry["fields"]["is_container"])
            self.assertEqual("physical", entry["container_profile"]["storage_kind"])
            self.assertNotIn("carry_limit_bonus", entry["attributes"])

    def test_offer_quantities_become_individual_prices_and_weights(self):
        cases = {
            "Бинты": (30, 0.2, "piece"),
            "Усовершенствованный бинт": (50, 0.2, "piece"),
            "Макибиши": (8, 0.1, "piece"),
            "Сенбоны": (8, 0.1, "piece"),
            "Леска": (30, 0.1, "metre"),
            "Чакропроводящая леска": (60, 0.1, "metre"),
            "Сверхтонкая леска": (120, 0.1, "metre"),
            "Трос": (80, 1, "metre"),
            "Чакропроводящий трос": (160, 1, "metre"),
        }
        for name, (price, weight, unit) in cases.items():
            with self.subTest(name=name):
                entry = self.entries[name]
                self.assertEqual(price, entry["fields"]["price_ryo"])
                self.assertEqual(weight, entry["fields"]["weight"])
                self.assertEqual(unit, entry["attributes"]["inventory_unit"])
        self.assertEqual(0.1, self.entries["Сенбоны"]["fields"]["projectiles_per_unit"])

    def test_every_physical_item_has_weight_and_a_matching_rule(self):
        items = [entry for entry in self.preview["entries"] if entry["kind"] == "item_template"]
        self.assertEqual(
            set(),
            {entry["name"] for entry in items if entry["fields"]["weight"] is None},
        )
        for entry in items:
            rule = entry["attributes"]["weight_rule"]
            if rule["reference_weight"] is not None:
                self.assertAlmostEqual(rule["reference_weight"] / rule["reference_quantity"], entry["fields"]["weight"])
            self.assertNotIn("pack_size", entry["fields"])
            self.assertNotIn("pack_size", entry["unknown_fields"])
        for name, weight in {
            "Утяжелители": 10,
            "Контракт призыва": 10,
            "Уникальные алгоритмы": 10,
            "Бронекостюм «Ястреб»": 50,
            "Фуума-Сюрикен": 10,
            "Тяжелый шлем": 10,
        }.items():
            entry = self.entries[name]
            self.assertEqual(weight, entry["fields"]["weight"])
            self.assertEqual("user_override", entry["attributes"]["weight_rule"]["basis"])
            self.assertNotIn("weight_requires_review", [issue["code"] for issue in entry["issues"]])

    def test_annotated_columns_and_values_fit_existing_typed_catalog_models(self):
        for entry in self.preview["entries"]:
            self.assertFalse(
                any(
                    issue["code"] in {"invalid_field_value", "unsupported_field", "unannotated_source"}
                    for issue in entry["issues"]
                ),
                entry["name"],
            )
            if entry["kind"] == "catalog_service":
                continue
            model = models.ItemTemplate if entry["kind"] == "item_template" else models.SocialTechnique
            for values, table in (
                (entry["fields"], model.__table__),
                (entry["container_profile"], models.ContainerProfile.__table__),
                (entry["puppet_component_profile"], models.PuppetComponentProfile.__table__),
            ):
                for name, value in (values or {}).items():
                    self.assertIn(name, table.c, entry["name"])
                    if value is None:
                        continue
                    kind = table.c[name].type
                    if isinstance(kind, sa.Enum):
                        self.assertIn(value, kind.enums, entry["name"])
                    elif isinstance(kind, sa.Boolean):
                        self.assertIs(type(value), bool, entry["name"])
                    elif isinstance(kind, sa.Integer):
                        self.assertIs(type(value), int, entry["name"])
                    elif isinstance(kind, sa.Numeric):
                        self.assertIn(type(value), (int, float), entry["name"])
