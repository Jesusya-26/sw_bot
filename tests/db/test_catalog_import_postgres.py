"""Catalog imports are atomic and do not overwrite existing definitions."""

import copy
import importlib
import os
import unittest
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import create_async_engine

from sw_bot.modules.catalogs.import_contract import digest, load_bundle

DSN = os.environ.get("SW_INVENTORY_TEST_URL")
ROOT = Path(__file__).parents[2]


@unittest.skipUnless(DSN, "requires a disposable migrated PostgreSQL")
@unittest.skipUnless((ROOT / "data/catalogs/sources/manifest.json").is_file(), "requires local catalog source files")
class CatalogImportPostgresTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        try:
            self.import_catalog = importlib.import_module("sw_bot.modules.catalogs.importer").import_catalog
        except ModuleNotFoundError:
            self.fail("Atomic catalog importer is not implemented.")
        self.engine = create_async_engine(DSN.replace("postgresql://", "postgresql+asyncpg://"))
        self.addAsyncCleanup(self.engine.dispose)
        self.connection = await self.engine.connect()
        self.addAsyncCleanup(self.connection.close)
        transaction = await self.connection.begin()
        self.addAsyncCleanup(transaction.rollback)
        await self.connection.execute(
            sa.text(
                "TRUNCATE workflow.catalog_entry_origins, workflow.catalog_source_documents, "
                "inventory.item_templates, shinobi.social_techniques RESTART IDENTITY CASCADE"
            )
        )
        self.bundle = load_bundle(ROOT / "data/catalogs/sources", ROOT / "data/catalogs/annotations")

    async def decisions(self):
        plan = await self.import_catalog(self.connection, self.bundle)
        decisions = plan["decisions_template"]
        decisions["reviewed"] = True
        return decisions

    async def count(self, table):
        return (await self.connection.execute(sa.text(f"SELECT count(*) FROM {table}"))).scalar_one()

    async def test_preview_writes_nothing_and_first_and_repeated_import_are_idempotent(self):
        decisions = await self.decisions()
        self.assertEqual(0, await self.count("workflow.catalog_source_documents"))
        plan = await self.import_catalog(self.connection, self.bundle, decisions, apply=True)
        self.assertTrue(plan["applied"])
        self.assertEqual(121, await self.count("workflow.catalog_entry_origins"))
        self.assertEqual(95, await self.count("inventory.item_templates"))
        self.assertEqual(26, await self.count("shinobi.social_techniques"))
        again = await self.import_catalog(self.connection, self.bundle, decisions, apply=True)
        self.assertEqual(121, again["summary"]["unchanged"])
        self.assertEqual(3, await self.count("workflow.catalog_source_documents"))
        self.assertEqual(30, await self.count("inventory.puppet_component_profiles"))
        self.assertEqual(12, await self.count("inventory.container_profiles"))
        dependency = (
            await self.connection.execute(
                sa.text(
                    "SELECT requires_component_template_id FROM inventory.puppet_component_profiles p "
                    "JOIN inventory.item_templates t USING(item_template_id) WHERE t.name='Улучшение подвижности'"
                )
            )
        ).scalar_one()
        self.assertIsNotNone(dependency)

    async def test_stale_catalog_or_changed_source_is_a_conflict(self):
        decisions = await self.decisions()
        await self.import_catalog(self.connection, self.bundle, decisions, apply=True)
        await self.connection.execute(sa.text("UPDATE inventory.item_templates SET price_ryo=999 WHERE name='Катана'"))
        with self.assertRaisesRegex(ValueError, "conflict"):
            await self.import_catalog(self.connection, self.bundle, decisions, apply=True)
        plan = await self.import_catalog(self.connection, self.bundle)
        self.assertEqual(1, plan["summary"]["conflict"])

    async def test_same_name_requires_explicit_mapping_and_never_overwrites_target(self):
        target = (
            await self.connection.execute(
                sa.text(
                    "INSERT INTO inventory.item_templates(code,name,weight) VALUES('legacy','Катана',50) RETURNING item_template_id"
                )
            )
        ).scalar_one()
        decisions = await self.decisions()
        entry = next(e for e in self.bundle["entries"] if e["name"] == "Катана")
        plan = await self.import_catalog(self.connection, self.bundle)
        row = next(e for e in plan["entries"] if e["code"] == entry["code"])
        decisions["entries"][entry["code"]] = {
            "action": "reuse",
            "target_id": target,
            "target_sha256": digest(row["matches"][0]["definition"]),
        }
        await self.import_catalog(self.connection, self.bundle, decisions, apply=True)
        weight = (
            await self.connection.execute(
                sa.text("SELECT weight FROM inventory.item_templates WHERE item_template_id=:id"), {"id": target}
            )
        ).scalar_one()
        self.assertEqual(50, weight)
        snapshot = (
            await self.connection.execute(
                sa.text("SELECT candidate FROM workflow.catalog_entry_origins WHERE code=:code"),
                {"code": entry["code"]},
            )
        ).scalar_one()
        self.assertEqual(10, snapshot["fields"]["weight"])

    async def test_late_database_failure_rolls_back_whole_import(self):
        self.bundle = copy.deepcopy(self.bundle)
        # Primitive contracts permit this; the model's cross-field constraint rejects it.
        entry = next(e for e in self.bundle["entries"] if e["name"] == "Большой рюкзак")
        entry["fields"]["is_container"] = False
        decisions = await self.decisions()
        with self.assertRaises(sa.exc.IntegrityError):
            async with self.connection.begin_nested():
                await self.import_catalog(self.connection, self.bundle, decisions, apply=True)
        self.assertEqual(0, await self.count("workflow.catalog_entry_origins"))
        self.assertEqual(0, await self.count("inventory.item_templates"))

    async def test_skipped_dependency_blocks_child_before_any_writes(self):
        decisions = await self.decisions()
        dependency = next(e for e in self.bundle["entries"] if e["name"] == "Высокая подвижность")
        decisions["entries"][dependency["code"]] = {"action": "skip"}
        with self.assertRaisesRegex(ValueError, "dependency"):
            await self.import_catalog(self.connection, self.bundle, decisions, apply=True)
        self.assertEqual(0, await self.count("workflow.catalog_entry_origins"))

    async def test_imported_alias_is_available_to_dossier_reference_matching(self):
        from sw_bot.modules.catalogs.service import lookup

        await self.import_catalog(self.connection, self.bundle, await self.decisions(), apply=True)
        rows = await lookup(self.connection, "item", "Укреплённый деревянный корпус")
        self.assertEqual(["Прочное дерево"], [row["name"] for row in rows])

    async def test_changed_source_evidence_cannot_replace_existing_import(self):
        await self.import_catalog(self.connection, self.bundle, await self.decisions(), apply=True)
        self.bundle["entries"][0]["source"]["content_sha256"] = "f" * 64
        decisions = await self.decisions()
        decisions["entries"][self.bundle["entries"][0]["code"]] = {"action": "create"}
        with self.assertRaisesRegex(ValueError, "conflict"):
            await self.import_catalog(self.connection, self.bundle, decisions, apply=True)

    async def test_source_changes_outside_catalog_fragment_are_also_conflicts(self):
        await self.import_catalog(self.connection, self.bundle, await self.decisions(), apply=True)
        self.bundle["sources"][0]["full_text"] += "\nChanged general rule."
        plan = await self.import_catalog(self.connection, self.bundle)
        self.assertGreater(plan["summary"].get("conflict", 0), 0)

    async def test_target_changed_after_first_reuse_review_is_rejected(self):
        await self.connection.execute(
            sa.text("INSERT INTO inventory.item_templates(code,name,weight) VALUES('legacy','Катана',50)")
        )
        plan = await self.import_catalog(self.connection, self.bundle)
        row = next(e for e in plan["entries"] if e["name"] == "Катана")
        decisions = plan["decisions_template"]
        decisions["reviewed"] = True
        match = row["matches"][0]
        decisions["entries"][row["code"]] = {
            "action": "reuse",
            "target_id": match["target_id"],
            "target_sha256": digest(match["definition"]),
        }
        await self.connection.execute(sa.text("UPDATE inventory.item_templates SET weight=10 WHERE code='legacy'"))
        with self.assertRaisesRegex(ValueError, "conflict"):
            await self.import_catalog(self.connection, self.bundle, decisions, apply=True)

    async def test_duplicate_names_inside_one_bundle_require_an_explicit_decision(self):
        other = copy.deepcopy(next(e for e in self.bundle["entries"] if e["name"] == "Катана"))
        other["code"] = "sw_duplicate_name"
        self.bundle["entries"].append(other)
        with self.assertRaisesRegex(ValueError, "name"):
            await self.import_catalog(self.connection, self.bundle, await self.decisions(), apply=True)
        self.assertEqual(0, await self.count("workflow.catalog_entry_origins"))
