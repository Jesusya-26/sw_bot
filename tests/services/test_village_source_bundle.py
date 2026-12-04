"""Source fidelity, content mapping, and hostile-input checks for village import."""

import copy
import hashlib
import importlib
import json
import os
import unittest
import zipfile
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory


class VillageSourceContractTests(unittest.TestCase):
    def setUp(self):
        self.contract = importlib.import_module("sw_bot.modules.villages.import_contract")
        raw = '{"messages": []}'
        self.bundle = {
            "schema_version": 1,
            "source_json": raw,
            "source_sha256": hashlib.sha256(raw.encode()).hexdigest(),
            "source_file_name": "result.json",
            "profile": {
                "code": "konoha",
                "leader_name": "Фугаку Учиха",
                "base_farms": 7,
                "base_mines": 5,
                "budget_ryo": 73525,
            },
            "awareness": [{"target_code": "iwa", "value": 9}],
            "mission_statistics": [{"rank": "D", "success_count": 29, "failure_count": 0}],
            "buildings": [
                {
                    "import_key": "tree",
                    "name": "Древо",
                    "building_type_code": "complex",
                    "description": "Описание",
                    "source_url": None,
                    "parent_key": None,
                    "is_complex": True,
                }
            ],
            "teams": [
                {
                    "import_key": "team-1",
                    "name": "Команда №1",
                    "description": "— Куби Номи",
                    "source_url": None,
                    "members": ["Куби Номи"],
                }
            ],
            "documents": [
                {
                    "import_key": "law",
                    "title": "Кодекс",
                    "kind": "document",
                    "body": None,
                    "source_url": "https://example.org/law",
                    "is_private": False,
                }
            ],
            "warnings": [],
        }

    def test_validation_returns_independent_plain_data(self):
        validated = self.contract.validate_bundle(self.bundle)
        self.assertEqual(self.bundle, validated)
        validated["profile"]["base_farms"] = 0
        self.assertEqual(7, self.bundle["profile"]["base_farms"])

    def test_rejects_unknown_fields_missing_values_bool_numbers_and_bad_hash(self):
        for key, value in [("extra", 1), ("source_sha256", "0" * 64), ("schema_version", True)]:
            bundle = copy.deepcopy(self.bundle)
            bundle[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.contract.validate_bundle(bundle)
        for key, value in [("budget_ryo", None), ("base_farms", True), ("base_mines", -1)]:
            bundle = copy.deepcopy(self.bundle)
            bundle["profile"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.contract.validate_bundle(bundle)

    def test_rejects_duplicate_keys_invalid_urls_unknown_parents_and_cycles(self):
        for mutate in [
            lambda b: b["buildings"].append(copy.deepcopy(b["buildings"][0])),
            lambda b: b["buildings"][0].update(parent_key="missing"),
            lambda b: b["buildings"][0].update(parent_key="tree"),
            lambda b: b["documents"][0].update(source_url="javascript:alert(1)"),
            lambda b: b["awareness"].append({"target_code": "iwa", "value": 1}),
            lambda b: b["awareness"][0].update(value=11),
            lambda b: b["mission_statistics"][0].update(rank="Z"),
            lambda b: b["teams"][0].update(members=["Куби Номи", "Куби Номи"]),
        ]:
            bundle = copy.deepcopy(self.bundle)
            mutate(bundle)
            with self.subTest(bundle=bundle), self.assertRaises(ValueError):
                self.contract.validate_bundle(bundle)

    def test_digest_ignores_order_and_transport_filename_but_binds_members(self):
        original = self.contract.bundle_digest(self.bundle)
        reordered = dict(reversed(list(self.bundle.items())))
        reordered["source_file_name"] = "export.json"
        self.assertEqual(original, self.contract.bundle_digest(reordered))
        self.assertEqual(original, self.contract.bundle_digest(self.bundle, {}))
        self.assertNotEqual(original, self.contract.bundle_digest(self.bundle, {"Куби Номи": 4}))
        with self.assertRaises(ValueError):
            self.contract.bundle_digest(self.bundle, {"Куби Номи": True})
        with self.assertRaises(ValueError):
            self.contract.bundle_digest(self.bundle, {"Несуществующий": 4})

    def test_rejects_duplicate_building_and_team_names_with_distinct_import_keys(self):
        for section in ("buildings", "teams"):
            bundle = copy.deepcopy(self.bundle)
            duplicate = copy.deepcopy(bundle[section][0])
            duplicate["import_key"] = "different-source-object"
            bundle[section].append(duplicate)
            with self.subTest(section=section), self.assertRaisesRegex(ValueError, "duplicate name"):
                self.contract.validate_bundle(bundle)

    def test_digest_accepts_positive_bigint_binding_ids_and_rejects_overflow(self):
        for character_id in (2**31, 2**63 - 1):
            with self.subTest(character_id=character_id):
                digest = self.contract.bundle_digest(self.bundle, {"Куби Номи": character_id})
                self.assertEqual(64, len(digest))
        for character_id in (0, -1, True, 2**63):
            with self.subTest(character_id=character_id), self.assertRaises(ValueError):
                self.contract.bundle_digest(self.bundle, {"Куби Номи": character_id})

    def test_malformed_json_values_raise_validation_error(self):
        for section, key, value in [
            ("profile", "code", []),
            ("buildings", "building_type_code", []),
            ("documents", "kind", {}),
            ("mission_statistics", "rank", []),
            ("awareness", "target_code", {}),
        ]:
            bundle = copy.deepcopy(self.bundle)
            row = bundle[section] if section == "profile" else bundle[section][0]
            row[key] = value
            with self.subTest(section=section), self.assertRaises(self.contract.BundleValidationError):
                self.contract.validate_bundle(bundle)

    def test_source_json_rejects_duplicate_keys_and_nonfinite_numbers(self):
        for raw in ['{"messages": [], "messages": []}', '{"messages": [], "x": NaN}']:
            bundle = copy.deepcopy(self.bundle)
            bundle["source_json"] = raw
            bundle["source_sha256"] = hashlib.sha256(raw.encode()).hexdigest()
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                self.contract.validate_bundle(bundle)


class KonohaSourceTests(unittest.TestCase):
    def setUp(self):
        self.source = importlib.import_module("sw_bot.modules.villages.source_bundle")
        self.directory = Path(self.enterContext(TemporaryDirectory(prefix="sw-bot-village-source-")))

    def test_portable_export_keeps_every_description_and_continuation_as_plain_text(self):
        ids = [
            2,
            6,
            10,
            12,
            13,
            15,
            17,
            21,
            23,
            24,
            26,
            29,
            30,
            32,
            34,
            38,
            42,
            46,
            47,
            55,
            56,
            57,
            58,
            59,
            60,
            62,
            63,
            64,
            65,
            66,
            67,
            68,
            69,
            70,
            71,
            72,
            73,
            74,
            76,
            79,
            81,
            86,
            87,
            88,
            89,
            90,
            91,
            92,
            93,
            94,
            96,
            98,
            99,
            100,
            101,
            102,
            103,
            106,
            107,
            108,
            110,
            111,
            112,
            113,
            114,
            115,
        ]
        messages = {i: {"id": i, "text": f"Полный исходный текст сообщения {i}\nКонец сообщения {i}."} for i in ids}
        messages[2]["text"] = [
            "Сводка. 73 525 рё\nОсведомлённость: 9",
            {"type": "text_link", "text": "Уголовный кодекс Страны Огня", "href": "https://example.org/law"},
            {"type": "text_link", "text": "Кланы", "href": "https://example.org/clans"},
        ]
        messages[6]["text"] = (
            "Команда №1:\n— Куби Номи\n— Бенико Шираюки\n\n"
            "Команда №3:\n— Хидехару Ушинатта\n— Ая Хьюга\n— Рудра Учиха\n\n"
            "Команда №7:\n— Сиро Иссия\n— Удзумэ Яманака\n\n_____\n\n"
            "Военная Полиция:\n• Горо Акимичи\n\nОтдел пыток и допросов (шпионы):\n• Хироши\n\n"
            "Отдел анализа (контршпионы):\n• Ая\n\nГоспиталь:\n• Нобу\n\nИнститут:\n• Сиро\n\n"
            "АНБУ:\n• Рудра\n\nОбратитесь к администрации."
        )
        path = self.directory / "fixture.json"
        raw = json.dumps({"messages": list(messages.values())}, ensure_ascii=False).encode("utf8")
        path.write_bytes(raw)
        bundle = self.source.prepare_konoha(path)
        self.assertEqual(raw, bundle["source_json"].encode("utf8"))
        self.assertEqual(54, sum(not b["is_complex"] for b in bundle["buildings"]))
        self.assertEqual(7, sum(b["building_type_code"] == "farm" for b in bundle["buildings"]))
        self.assertEqual(6, sum(b["building_type_code"] == "mine" for b in bundle["buildings"]))
        for message_id in set(ids) - {2, 6, 47}:
            bodies = [b["description"] for b in bundle["buildings"]]
            self.assertEqual(1, sum(messages[message_id]["text"] in body for body in bodies))
        self.assertEqual(3, len(bundle["teams"]))
        self.assertNotIn("characters", bundle)
        self.assertEqual(6, sum(d["kind"] == "organization" for d in bundle["documents"]))

    def test_zip_rejects_traversal_windows_paths_duplicates_symlinks_and_many_files(self):
        for name in ["../result.json", "/result.json", "C:/result.json", "dir\\result.json"]:
            path = self.directory / "bad.zip"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr(name, '{"messages": []}')
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.source.prepare_konoha(path)
        path = self.directory / "symlink.zip"
        with zipfile.ZipFile(path, "w") as archive:
            entry = zipfile.ZipInfo("result.json")
            entry.create_system = 3
            entry.external_attr = 0o120777 << 16
            archive.writestr(entry, "target")
        with self.assertRaises(ValueError):
            self.source.prepare_konoha(path)

    def test_rejects_oversized_json_malformed_json_and_unrelated_exports(self):
        path = self.directory / "result.json"
        for raw in [b"x" * (10 * 1024 * 1024 + 1), b"not json", b'{"messages": []}']:
            path.write_bytes(raw)
            with self.subTest(size=len(raw)), self.assertRaises(ValueError):
                self.source.prepare_konoha(path)

    def test_rejects_ambiguous_duplicate_oversized_and_bomb_zip_members(self):
        for entries, compression in [
            ([("a.json", b"{}"), ("b.json", b"{}")], zipfile.ZIP_STORED),
            ([("result.json", b"{}"), ("RESULT.JSON", b"{}")], zipfile.ZIP_STORED),
            ([("result.json", b"x" * (10 * 1024 * 1024 + 1))], zipfile.ZIP_STORED),
            ([("result.json", b"x" * (2 * 1024 * 1024))], zipfile.ZIP_DEFLATED),
            ([(f"entry-{i}", b"") for i in range(4097)], zipfile.ZIP_STORED),
        ]:
            path = self.directory / "bad.zip"
            with zipfile.ZipFile(path, "w", compression=compression) as archive:
                for name, raw in entries:
                    archive.writestr(name, raw)
            with self.subTest(count=len(entries), compression=compression), self.assertRaises(ValueError):
                self.source.prepare_konoha(path)

    def test_original_export_preserves_raw_source_and_complete_mapped_content(self):
        fixture_path = os.getenv("SW_TEST_KONOHA_EXPORT")
        if not fixture_path:
            self.skipTest("Set SW_TEST_KONOHA_EXPORT to the original Telegram export archive")
        archive_path = Path(fixture_path)
        bundle = self.source.prepare_konoha(archive_path)
        self.assertEqual("cd0264867dda3508c1fe17d34073e3640c0beb8ecc1ac054a6a5aa4b434d8157", bundle["source_sha256"])
        self.assertEqual("result.json", bundle["source_file_name"])
        self.assertEqual(657300, len(bundle["source_json"].encode("utf8")))
        with zipfile.ZipFile(archive_path) as archive:
            self.assertEqual(archive.read("ChatExport_2026-10-20/result.json"), bundle["source_json"].encode("utf8"))
        self.assertEqual(
            {"code": "konoha", "leader_name": "Фугаку Учиха", "base_farms": 7, "base_mines": 5, "budget_ryo": 73525},
            bundle["profile"],
        )
        counts = Counter(b["building_type_code"] for b in bundle["buildings"])
        self.assertEqual(
            {
                "defensive": 12,
                "operational": 5,
                "mine": 6,
                "farm": 7,
                "industrial": 2,
                "entertainment": 19,
                "special": 3,
                "complex": 1,
            },
            dict(counts),
        )
        by_id = {int(b["source_url"].rsplit("/", 1)[1]): b for b in bundle["buildings"]}
        self.assertEqual("Парк Сенджу", by_id[38]["name"])
        self.assertEqual("Двор Лапки леса", by_id[65]["name"])
        self.assertIn("Глава полиции", by_id[10]["description"])
        self.assertIn("ИБИКИ МОРИНО", by_id[13]["description"])
        self.assertIn("ПАШКЕ УЧИХА", by_id[94]["description"])
        for text in ["АДМИНИСТРАТИВНЫЙ КОРПУС", "ЛЕС СМЕРТИ", "АРЕНА"]:
            self.assertIn(text, by_id[73]["description"])
        self.assertIn("ВЛАДЕЛЬЦЫ УСАДЬБЫ", by_id[111]["description"])
        self.assertIn("Мио Сенджу", by_id[111]["description"])
        self.assertEqual(by_id[67]["import_key"], by_id[68]["parent_key"])
        self.assertEqual(by_id[67]["import_key"], by_id[69]["parent_key"])
        self.assertEqual(by_id[67]["import_key"], by_id[70]["parent_key"])
        self.assertEqual(by_id[86]["import_key"], by_id[90]["parent_key"])
        self.assertEqual(by_id[21]["import_key"], by_id[98]["parent_key"])
        self.assertEqual(["Команда №1", "Команда №3", "Команда №7"], [t["name"] for t in bundle["teams"]])
        self.assertEqual(["Хидехару Ушинатта", "Ая Хьюга", "Рудра Учиха"], bundle["teams"][1]["members"])
        self.assertTrue(any(d["kind"] == "organization" and "Горо Акимичи" in d["body"] for d in bundle["documents"]))
        public = "\n".join(d["body"] or "" for d in bundle["documents"] if not d["is_private"])
        self.assertNotIn("73 525", public)
        self.assertNotIn("Осведомлённость", public)
        self.assertTrue(any(d["is_private"] and "73 525" in (d["body"] or "") for d in bundle["documents"]))
        for title in ["Уголовный кодекс Страны Огня", "Кланы"]:
            doc = next(d for d in bundle["documents"] if d["title"] == title)
            self.assertIsNone(doc["body"])
            self.assertTrue(doc["source_url"].startswith("https://telegra.ph/"))
        self.assertTrue(any("Ая" in warning and "Мио" in warning for warning in bundle["warnings"]))
