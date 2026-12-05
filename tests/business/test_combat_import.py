"""Imported custom costs and access restrictions retain their game meaning."""

import copy
import importlib
import json
import unittest
from pathlib import Path

from sw_bot.modules.catalogs.technique_rules import normalize_combat_values


class CombatImportCostTests(unittest.TestCase):
    def test_free_activation_override_survives_normalization(self):
        result = normalize_combat_values({"rank": "A", "activation_cost_override": 0})
        self.assertEqual(0, result["activation_chakra_cost"])

    def test_invalid_activation_override_is_rejected(self):
        for value in (-1, True, float("inf"), "free"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize_combat_values({"rank": "A", "activation_cost_override": value})

    def test_override_can_be_cleared_to_restore_rank_cost(self):
        result = normalize_combat_values({"rank": "A", "activation_cost_override": None})
        self.assertEqual(15, result["activation_chakra_cost"])


class CombatAccessTests(unittest.TestCase):
    def test_access_requires_every_populated_link(self):
        try:
            accessible = importlib.import_module("sw_bot.modules.catalogs.technique_access").can_learn
        except ModuleNotFoundError:
            self.fail("Technique access policy is not implemented")
        character = {"character_id": 7, "clan_id": 2}
        cases = [
            ({}, None, True),
            ({"clan_id": 2}, None, False),
            ({"clan_id": 2}, character, True),
            ({"clan_id": 3}, character, False),
            ({"owner_character_id": 7}, character, True),
            ({"owner_character_id": 8}, character, False),
            ({"owner_character_id": 7, "clan_id": 3}, character, False),
            ({"owner_character_id": 7, "clan_id": 2}, character, True),
        ]
        for technique, owner, expected in cases:
            with self.subTest(technique=technique, character=owner):
                self.assertEqual(expected, accessible(technique, owner))


@unittest.skipUnless(
    (Path(__file__).parents[2] / "data/catalogs/combat-techniques/normalized.json").is_file(),
    "requires the local combat catalog",
)
class CombatBundleTests(unittest.TestCase):
    def test_bundle_keeps_all_occurrences_once_and_loads_custom_costs(self):
        try:
            module = importlib.import_module("sw_bot.modules.catalogs.combat_import")
        except ModuleNotFoundError:
            self.fail("Combat import is not implemented")
        root = Path(__file__).parents[2] / "data/catalogs/combat-techniques"
        bundle = module.load_combat_bundle(root / "normalized.json")
        self.assertEqual(101, len(bundle["entries"]))
        occurrences = [key for entry in bundle["entries"] for key in entry["source_occurrences"]]
        self.assertEqual(107, len(occurrences))
        self.assertEqual(107, len(set(occurrences)))
        fields = {entry["fields"]["name"]: entry["fields"] for entry in bundle["entries"]}
        self.assertEqual(0, fields["Изменение отшельника"]["activation_chakra_cost"])
        self.assertEqual(1, fields["Техника перевоплощения"]["maintenance_chakra_cost"])
        self.assertIn("7 природной чакры", fields["Поршневый кулак"]["description"])
        self.assertNotIn("Контроль чакры:", fields["Скрытый камуфляж"]["description"])

    def test_bundle_rejects_duplicate_identity(self):
        try:
            module = importlib.import_module("sw_bot.modules.catalogs.combat_import")
        except ModuleNotFoundError:
            self.fail("Combat import is not implemented")
        root = Path(__file__).parents[2] / "data/catalogs/combat-techniques"
        bundle = json.loads((root / "normalized.json").read_text(encoding="utf-8"))
        bundle["entries"].append(copy.deepcopy(bundle["entries"][0]))
        with self.assertRaises(ValueError):
            module.validate_bundle(bundle)


class CombatAliasTests(unittest.IsolatedAsyncioTestCase):
    async def test_alias_lookup_works_with_the_test_database_backend(self):
        import sqlalchemy as sa

        from sw_bot.database.models import CombatTechnique, CombatTechniqueImport
        from sw_bot.modules.catalogs.service import lookup
        from tests.business.storage import SqlManager

        manager = SqlManager()
        self.addCleanup(manager.engine.dispose)
        async with manager.transaction() as connection:
            identifier = (
                await connection.execute(
                    sa.insert(CombatTechnique)
                    .values(name="Каноническое название")
                    .returning(CombatTechnique.combat_technique_id)
                )
            ).scalar_one()
            await connection.execute(
                sa.insert(CombatTechniqueImport).values(
                    source_key="test_alias",
                    combat_technique_id=identifier,
                    source_sha256="0" * 64,
                    definition_sha256="1" * 64,
                    snapshot={"alias_keys": ["старое название"]},
                )
            )
            matches = await lookup(connection, "combat", "Старое название")
            self.assertEqual([identifier], [row["combat_technique_id"] for row in matches])
