"""Check source coverage and descriptive-only clan catalog preparation."""

import hashlib
import json
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from sw_bot.modules.catalogs.clan_source_bundle import (
    build_clan_bundle,
    content_digest,
    plain_source_text,
    source_text,
)
from sw_bot.modules.catalogs.lineage_text import join_lineage_rules, normalize_lineage_text

CATALOG_ROOT = Path(__file__).resolve().parents[2] / "data" / "catalogs"


@unittest.skipUnless(
    (CATALOG_ROOT / "sources/lineages/clans-manifest.json").is_file(), "requires the local lineage sources"
)
class ClanSourceBundleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bundle = build_clan_bundle(CATALOG_ROOT)
        cls.by_code = {entry["code"]: entry for entry in cls.bundle["entries"] + cls.bundle["standalone_features"]}

    def test_committed_bundle_matches_deterministic_source_build(self):
        saved = json.loads((CATALOG_ROOT / "clans.json").read_text(encoding="utf-8"))
        self.assertEqual(saved, self.bundle)
        expected_digest = saved.pop("bundle_sha256")
        self.assertEqual(
            expected_digest,
            hashlib.sha256(
                json.dumps(saved, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest(),
        )

    def test_plain_text_excludes_article_decoration_and_keeps_rules(self):
        uchiha = self.by_code["uchiha"]
        self.assertTrue(uchiha["description"].startswith("Клан Учиха"))
        self.assertNotIn("Человек, познавая любовь", uchiha["description"])
        self.assertNotIn("Эмблема", uchiha["description"])
        self.assertIn("Особенность: Шаринган", uchiha["bonuses"])
        self.assertIn("требуют чакру на активацию и поддержание", uchiha["bonuses"])
        self.assertIn("Человек, познавая любовь", uchiha["source"]["raw_text"])
        self.assertIn("Чунин", self.by_code["mokuton"]["bonuses"])
        self.assertIn("ИЛИ", self.by_code["clanless"]["bonuses"])

    def test_genome_variants_keep_only_their_mechanics_and_shared_choices(self):
        self.assertFalse("yoton" in self.by_code)
        self.assertFalse("futton" in self.by_code)
        expected = {
            "yoton_lava": ("yoton", "лава", "продолжают наносить урон"),
            "yoton_rubber": ("yoton", "резина", "рикошетя"),
            "yoton_lime": ("yoton", "известь", "парализовать на ход"),
            "futton_acid": ("futton", "кислота", "-1 ОП"),
            "futton_boil": ("futton", "кипение", "не получает никаких дебаффов"),
        }
        for code, (base, form, rule) in expected.items():
            entry = self.by_code[code]
            self.assertEqual(base, entry["base_code"])
            self.assertEqual([form], [value.lower() for value in entry["forms"]])
            self.assertIn(rule, entry["bonuses"])
            self.assertIn("без бонуса к характеристикам", entry["bonuses"])
        self.assertNotIn("рикошетя", self.by_code["yoton_lava"]["bonuses"])
        self.assertNotIn("парализовать на ход", self.by_code["yoton_rubber"]["bonuses"])
        self.assertNotIn("-1 ОП", self.by_code["futton_boil"]["bonuses"])

    def test_juin_keeps_madness_and_does_not_copy_clan_stat_bonus(self):
        entry = self.by_code["juin"]
        self.assertEqual("Джуин", entry["name"])
        self.assertEqual(["jugo"], entry["related_affiliations"])
        self.assertIn("Третья стадия безумия", entry["bonuses"])
        self.assertIn("0 интеллекта", entry["bonuses"])
        self.assertIn("нельзя запечатать", entry["bonuses"])
        self.assertNotIn("+5 Чакра", entry["bonuses"])
        self.assertIn("+5 Чакра", self.by_code["jugo"]["bonuses"])
        for record in self.bundle["entries"]:
            if record["kind"] == "element":
                self.assertEqual(
                    not record["is_dojutsu"] and record["code"] != "sakon_ukon", record["has_chakra_control"]
                )

    def test_all_article_sections_have_exactly_one_reviewed_classification(self):
        expected = {
            "Kanonichnye-klany-08-31": {7, 19, 29, 39, 47, 57, 67, 77, 87, 97, 108, 116},
            "Nejtralnye-klany-09-05": {5, 15, 26, 38, 48, 58, 66},
            "Nekanonnye-klany-09-05": {6, 17, 28, 42, 53, 64, 75, 88, 103, 112, 118},
            "Urody-i-Ublyudki-klany-11-08": {7, 21, 32, 41, 52, 61},
        }
        actual = {path: set() for path in expected}
        for section in self.bundle["covered_sections"]:
            start = int(section["node_path"])
            self.assertNotIn(start, actual[section["article_path"]])
            actual[section["article_path"]].add(start)
        self.assertEqual(expected, actual)
        self.assertEqual(
            {"affiliation": 3, "clan": 25, "element": 18, "standalone_feature": 3},
            dict(Counter(entry["kind"] for entry in self.by_code.values())),
        )
        self.assertEqual(49, len(self.by_code))

    def test_snapshots_and_each_feature_match_their_provenance(self):
        articles = {}
        for source in self.bundle["sources"]:
            raw = (CATALOG_ROOT / "sources" / "lineages" / source["raw_file"]).read_bytes()
            content = json.loads(raw)["result"]["content"]
            self.assertEqual(hashlib.sha256(raw).hexdigest(), source["raw_sha256"])
            self.assertEqual(content_digest(content), source["content_sha256"])
            articles[source["article_path"]] = content
        for entry in self.by_code.values():
            self.assertEqual(
                hashlib.sha256(entry["source"]["raw_text"].encode("utf-8")).hexdigest(),
                entry["source"]["text_sha256"],
            )
            for feature in entry["features"]:
                source = feature["source"]
                content = articles[source["article_path"]]
                texts = []
                for path in source.get("node_paths", [source["node_path"]]):
                    indexes = [int(index) for index in path.split(".")]
                    node = content[indexes[0]]
                    for index in indexes[1:]:
                        node = node["children"][index]
                    texts.append(source_text(node))
                self.assertEqual("\n\n".join(texts), feature["description"])
                self.assertEqual(feature["description"], source["raw_text"])
                self.assertEqual(hashlib.sha256(source["raw_text"].encode("utf-8")).hexdigest(), source["text_sha256"])
                self.assertEqual("descriptive_only", feature["effect_policy"])

    def test_conditional_and_mutually_exclusive_benefits_are_not_flat_grants(self):
        self.assertEqual("family", self.by_code["ushinatta"]["affiliation_kind"])
        self.assertEqual("review_required", self.by_code["ushinatta"]["features"][0]["acquisition"])
        self.assertIn("будущие", self.by_code["ushinatta"]["issues"][0]["message"])
        self.assertEqual("cult", self.by_code["jashin"]["affiliation_kind"])
        self.assertEqual("none", self.by_code["clanless"]["affiliation_kind"])
        self.assertIn("ИЛИ", self.by_code["clanless"]["features"][0]["description"])
        self.assertIn("без бонуса", self.by_code["yoton_lava"]["bonuses"])
        self.assertIn("без бонуса", self.by_code["futton_acid"]["bonuses"])
        self.assertIn("Чунин", self.by_code["senju"]["related_elements"][0]["conditions"][0])
        self.assertEqual(2, self.by_code["sakon_ukon"]["role_limit"])
        for code in ("jiton_metal_sand", "jiton_weapon_magnetization"):
            self.assertEqual("element", self.by_code[code]["kind"])
            self.assertEqual("jiton", self.by_code[code]["base_code"])
        for entry in self.bundle["entries"]:
            for related in entry.get("related_elements", []):
                self.assertEqual("eligibility_only", related["effect_policy"])
                self.assertEqual("element", self.by_code[related["code"]]["kind"])
        self.assertTrue(all(self.by_code[code]["is_dojutsu"] for code in ("sharingan", "byakugan", "kumogan")))
        self.assertEqual(
            ["tomoe_1", "tomoe_2", "tomoe_3", "mangekyo"],
            [stage["code"] for stage in self.by_code["sharingan"]["stages"]],
        )
        self.assertEqual(
            [f"rank_{rank}" for rank in range(1, 7)],
            [stage["code"] for stage in self.by_code["byakugan"]["stages"]],
        )
        self.assertEqual([], self.by_code["kumogan"]["stages"])

    def test_every_rules_list_in_a_playable_section_is_projected_as_text(self):
        annotations = json.loads((CATALOG_ROOT / "annotations" / "lineages" / "clans.json").read_text(encoding="utf-8"))
        for section in annotations["sections"]:
            article = section["article_path"]
            content = json.loads((CATALOG_ROOT / "sources" / "lineages" / f"{article}.json").read_bytes())["result"][
                "content"
            ]
            covered_paths = set()
            for entry in self.by_code.values():
                if entry["source"]["article_path"] != article:
                    continue
                for feature in entry["features"]:
                    covered_paths.update(feature["source"].get("node_paths", [feature["source"]["node_path"]]))
                    covered_paths.update(source["node_path"] for source in feature["condition_sources"])
            for index in range(section["start"], section["end"]):
                node = content[index]
                if node.get("tag") not in {"ul", "ol"}:
                    continue
                for child_index, child in enumerate(node.get("children", [])):
                    if not source_text(child).strip():
                        continue
                    child_path = f"{index}.{child_index}"
                    self.assertTrue(
                        any(child_path == path or child_path.startswith(path + ".") for path in covered_paths),
                        f"Unprojected rules list item: {article}:{child_path}",
                    )

    def test_changed_raw_source_is_rejected_before_preparation(self):
        original_read = Path.read_bytes

        def modified_read(path):
            original = original_read(path)
            return original + b" " if path.name == "Kanonichnye-klany-08-31.json" else original

        with patch.object(Path, "read_bytes", modified_read):
            with self.assertRaisesRegex(ValueError, "Raw source digest mismatch"):
                build_clan_bundle(CATALOG_ROOT)


class LineagePlainTextTests(unittest.TestCase):
    def test_inline_emphasis_does_not_split_words_and_rule_items_keep_boundaries(self):
        node = {
            "tag": "blockquote",
            "children": [
                {
                    "tag": "p",
                    "children": ["Нужна ", {"tag": "strong", "children": ["чакра"]}, " на поддержку."],
                },
                {
                    "tag": "ul",
                    "children": [
                        {"tag": "li", "children": ["Один бонус."]},
                        {"tag": "li", "children": ["Второй бонус."]},
                    ],
                },
            ],
        }
        self.assertEqual(
            "Нужна чакра на поддержку.\n\nОдин бонус.\n\nВторой бонус.",
            normalize_lineage_text(plain_source_text(node)),
        )

    def test_shared_conditions_are_deduplicated_without_removing_choice_separator(self):
        text = join_lineage_rules(
            [
                "Сначала бонус или техника.",
                "ИЛИ",
                "Особый талант.",
                "Только после признания.",
                "Только после признания.",
            ]
        )
        self.assertIn("\n\nИЛИ\n\n", text)
        self.assertEqual(1, text.count("Только после признания."))


if __name__ == "__main__":
    unittest.main()
