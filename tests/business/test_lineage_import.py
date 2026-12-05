"""Keep source imports complete, idempotent and separate from personal grants."""

import json
import unittest
from copy import deepcopy
from pathlib import Path

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.database import models as db
from tests.business.test_catalog_administration import CatalogAdministrationFixture


@unittest.skipUnless(Path("data/catalogs/clans.json").is_file(), "requires the local lineage catalog")
class LineageImportTests(CatalogAdministrationFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.bundle = json.loads(Path("data/catalogs/clans.json").read_text(encoding="utf-8"))

    async def test_obsolete_mixed_genomes_cannot_be_recreated_from_an_old_bundle(self):
        for code in ("yoton", "futton"):
            with self.subTest(code=code):
                bundle = deepcopy(self.bundle)
                entry = next(row for row in bundle["entries"] if row["kind"] == "element")
                entry["code"] = code
                with self.assertRaises(ApplicationValidationError) as caught:
                    await self.service.import_lineages(telegram_id=101, bundle=bundle)
                self.assertIn("конкретн", caught.exception.public_message)

    async def test_source_village_full_name_links_the_existing_canonical_code(self):
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(db.Village).where(db.Village.village_id == 1).values(code="konoha"))
        plan = await self.service.import_lineages(telegram_id=101, bundle=self.bundle)
        uchiha = next(entry for entry in plan["entries"] if entry["name"] == "Учиха")
        self.assertEqual(1, uchiha["values"]["fields"]["village_id"])

    async def test_reviewed_source_update_keeps_the_current_village_binding(self):
        plan = await self.service.import_lineages(telegram_id=101, bundle=self.bundle)
        await self.service.import_lineages(
            telegram_id=101, bundle=self.bundle, decisions=plan["decisions_template"], apply=True
        )
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(db.Clan).where(db.Clan.name == "Учиха").values(village_id=None))
        changed = await self.service.import_lineages(telegram_id=101, bundle=self.bundle)
        uchiha = next(entry for entry in changed["entries"] if entry["code"] == "uchiha")
        decisions = {
            "bundle_sha256": changed["bundle_sha256"],
            "entries": {
                "uchiha": {
                    "action": "update",
                    "entry_id": uchiha["entry_id"],
                    "expected_revision": uchiha["expected_revision"],
                }
            },
        }
        reviewed = await self.service.import_lineages(telegram_id=101, bundle=self.bundle, decisions=decisions)
        update = next(entry for entry in reviewed["entries"] if entry["code"] == "uchiha")
        self.assertIsNone(update["values"]["fields"]["village_id"])

    async def test_all_confirmed_clans_and_genomes_import_without_personal_grants(self):
        plan = await self.service.import_lineages(telegram_id=101, bundle=self.bundle)
        self.assertEqual(46, plan["summary"]["create"])
        with self.manager.engine.connect() as connection:
            self.assertEqual(0, connection.execute(sa.select(sa.func.count()).select_from(db.Clan)).scalar_one())
        result = await self.service.import_lineages(
            telegram_id=101, bundle=self.bundle, decisions=plan["decisions_template"], apply=True
        )
        self.assertTrue(result["applied"])
        again = await self.service.import_lineages(telegram_id=101, bundle=self.bundle)
        self.assertEqual(46, again["summary"]["unchanged"])
        with self.manager.engine.connect() as connection:
            self.assertEqual(28, connection.execute(sa.select(sa.func.count()).select_from(db.Clan)).scalar_one())
            self.assertEqual(18, connection.execute(sa.select(sa.func.count()).select_from(db.Element)).scalar_one())
            self.assertEqual(
                46,
                connection.execute(sa.select(sa.func.count()).select_from(db.LineageCatalogOrigin)).scalar_one(),
            )
            self.assertEqual(
                0,
                connection.execute(sa.select(sa.func.count()).select_from(db.CharacterFeature)).scalar_one(),
            )
            self.assertEqual(
                0,
                connection.execute(sa.select(sa.func.count()).select_from(db.CharacterCombatTechnique)).scalar_one(),
            )

    async def test_live_catalog_edit_is_a_conflict_on_reimport(self):
        plan = await self.service.import_lineages(telegram_id=101, bundle=self.bundle)
        await self.service.import_lineages(
            telegram_id=101, bundle=self.bundle, decisions=plan["decisions_template"], apply=True
        )
        targets = await self.service.search_entries(telegram_id=101, kind="clan", query="Учиха")
        entry = await self.service.get_entry(telegram_id=101, kind="clan", entry_id=targets["entries"][0]["entry_id"])
        await self.service.save_entry(
            telegram_id=101,
            kind="clan",
            entry_id=entry["entry_id"],
            expected_revision=entry["revision"],
            values={"fields": {"description": "Исправление администратора"}},
        )
        repeated = await self.service.import_lineages(telegram_id=101, bundle=self.bundle)
        self.assertEqual(1, repeated["summary"]["conflict"])
        with self.assertRaises(ConflictError):
            await self.service.import_lineages(
                telegram_id=101, bundle=self.bundle, decisions=plan["decisions_template"], apply=True
            )
