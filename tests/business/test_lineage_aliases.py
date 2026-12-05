"""Resolve reviewed lineage aliases without stale bindings or implicit genome grants."""

import json
import unittest
from pathlib import Path

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.database import models as db
from sw_bot.modules.catalogs.service import lookup, resolve
from tests.business.test_catalog_administration import CatalogAdministrationFixture


@unittest.skipUnless(Path("data/catalogs/clans.json").is_file(), "requires the local lineage catalog")
class LineageAliasTests(CatalogAdministrationFixture, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        bundle = json.loads(Path("data/catalogs/clans.json").read_text(encoding="utf-8"))
        plan = await self.service.import_lineages(telegram_id=101, bundle=bundle)
        await self.service.import_lineages(
            telegram_id=101, bundle=bundle, decisions=plan["decisions_template"], apply=True
        )

    async def test_explicit_genome_aliases_resolve_imported_definitions(self):
        async with self.manager.transaction() as connection:
            for reference, code in (
                ("Хьётон", "hyoton"),
                ("Хьетон", "hyoton"),
                ("Шакутон", "shakuton"),
                ("Йотон Лава", "yoton_lava"),
                ("Футтон Кислота", "futton_acid"),
                ("ККГ Джуго", "juin"),
            ):
                with self.subTest(reference=reference):
                    matches = await lookup(connection, "element", reference)
                    self.assertEqual([code], [row["code"] for row in matches])
                    self.assertEqual(
                        matches[0]["element_id"],
                        await resolve(
                            connection,
                            "element",
                            reference,
                            "genomes.0.name",
                            {},
                            metadata={"kind": "kekkei_genkai"},
                        ),
                    )
            canonical = await lookup(connection, "element", "Шакутон (Жар)")
            self.assertEqual(1, len(canonical))
            self.assertEqual(
                0,
                (await connection.execute(sa.select(sa.func.count()).select_from(db.CharacterElement))).scalar_one(),
            )

    async def test_shared_jiton_alias_keeps_both_reviewed_variants_ambiguous(self):
        async with self.manager.transaction() as connection:
            matches = await lookup(connection, "element", "Джитон")
            self.assertEqual({"jiton_metal_sand", "jiton_weapon_magnetization"}, {row["code"] for row in matches})
            with self.assertRaises(ApplicationValidationError):
                await resolve(connection, "element", "Джитон", "genomes.0.name", {})
            chosen = next(row for row in matches if row["code"] == "jiton_metal_sand")
            self.assertEqual(
                chosen["element_id"],
                await resolve(
                    connection,
                    "element",
                    "Джитон",
                    "genomes.0.name",
                    {"genomes.0.name": {"existing_id": chosen["element_id"]}},
                ),
            )

    async def test_unspecified_yoton_and_futton_forms_require_an_explicit_choice(self):
        async with self.manager.transaction() as connection:
            for name, codes in (
                ("Йотон", {"yoton_lava", "yoton_rubber", "yoton_lime"}),
                ("Футтон", {"futton_acid", "futton_boil"}),
            ):
                matches = await lookup(connection, "element", name)
                self.assertEqual(codes, {row["code"] for row in matches})
                with self.assertRaises(ApplicationValidationError):
                    await resolve(connection, "element", name, "genomes.0.name", {})

    async def test_admin_edit_disables_old_alias_without_hiding_live_canonical_name(self):
        with self.manager.engine.connect() as connection:
            identifier = connection.scalar(sa.select(db.Element.element_id).where(db.Element.code == "hyoton"))
        entry = await self.service.get_entry(telegram_id=101, kind="element", entry_id=identifier)
        await self.service.save_entry(
            telegram_id=101,
            kind="element",
            entry_id=identifier,
            expected_revision=entry["revision"],
            values={"fields": {"description": "Новое проверенное правило."}},
        )
        async with self.manager.transaction() as connection:
            self.assertEqual([], await lookup(connection, "element", "Хьётон"))
            self.assertEqual(
                [identifier],
                [row["element_id"] for row in await lookup(connection, "element", "Хьетон (Лёд)")],
            )

    async def test_aliases_remain_typed_and_do_not_infer_related_genomes_or_prefixes(self):
        async with self.manager.transaction() as connection:
            matches = await lookup(connection, "clan", "Джашин")
            self.assertEqual(["cult"], [row["affiliation_kind"] for row in matches])
            self.assertEqual([], await lookup(connection, "element", "Джашин"))
            self.assertEqual([], await lookup(connection, "element", "Учиха"))
            self.assertEqual([], await lookup(connection, "element", "Хьё"))


if __name__ == "__main__":
    unittest.main()
