"""Preserve village information while completing only eligible awareness pairs."""

import importlib
import os
import sqlite3
import unittest
from unittest.mock import patch
from uuid import uuid4

import asyncpg

MIGRATION = "sw_bot.database.migrations.versions.2026-10-20_j39ea6bee523_village_awareness"


class VillageAwarenessSeedTests(unittest.TestCase):
    def setUp(self):
        self.migration = importlib.import_module(MIGRATION)
        self.connection = sqlite3.connect(":memory:")
        self.addCleanup(self.connection.close)
        self.connection.executescript(
            "CREATE TABLE villages(village_id INTEGER PRIMARY KEY,code TEXT UNIQUE,"
            "name TEXT,full_name TEXT,status TEXT);"
            "CREATE TABLE village_awareness(source_village_id INTEGER,target_village_id INTEGER,value INTEGER,"
            "PRIMARY KEY(source_village_id,target_village_id));"
            "INSERT INTO villages VALUES(1,'konoha','Коноха','Конохагакуре','active'),"
            "(2,'iwa','Ива','Ивагакуре','active'),(3,'suna','Суна','Сунагакуре','active');"
            "INSERT INTO village_awareness VALUES(1,2,7);"
        )

    def apply_seed(self):
        for statement in (self.migration.SEED_SHIGA, self.migration.FILL_AWARENESS):
            self.connection.execute(
                statement.replace("villages.villages", "villages").replace(
                    "villages.village_awareness", "village_awareness"
                )
            )

    def test_fill_is_idempotent_and_preserves_existing_values(self):
        self.apply_seed()
        self.apply_seed()
        villages = dict(self.connection.execute("SELECT code,village_id FROM villages"))
        self.assertIn("shiga", villages)
        rows = list(self.connection.execute("SELECT source_village_id,target_village_id,value FROM village_awareness"))
        self.assertEqual(6, len(rows))
        self.assertIn((1, 2, 7), rows)
        self.assertTrue(all(source != target and 3 not in (source, target) for source, target, _ in rows))
        self.assertEqual(5, sum(value == 0 for _, _, value in rows))

    def test_seed_preserves_an_existing_shiga_name_and_missing_fields(self):
        self.connection.execute("INSERT INTO villages VALUES(8,'shiga','Своё название',NULL,'active')")
        self.apply_seed()
        self.assertEqual(
            (8, "Своё название", None),
            self.connection.execute("SELECT village_id,name,full_name FROM villages WHERE code='shiga'").fetchone(),
        )

    def test_downgrade_keeps_used_shiga_and_awareness_data(self):
        self.apply_seed()
        before = list(self.connection.execute("SELECT * FROM village_awareness"))
        with patch.object(self.migration.op, "execute") as execute:
            self.migration.downgrade()
        self.assertTrue(all(str(call.args[0]).strip().startswith("DROP ") for call in execute.call_args_list))
        self.assertIsNotNone(self.connection.execute("SELECT village_id FROM villages WHERE code='shiga'").fetchone())
        self.assertEqual(before, list(self.connection.execute("SELECT * FROM village_awareness")))


@unittest.skipUnless(os.environ.get("SW_TEST_POSTGRES_DSN"), "requires a disposable migrated PostgreSQL database")
class VillageAwarenessPostgresTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.connection = await asyncpg.connect(os.environ["SW_TEST_POSTGRES_DSN"])
        self.addAsyncCleanup(self.connection.close)
        transaction = self.connection.transaction()
        await transaction.start()

        async def rollback():
            await transaction.rollback()

        self.addAsyncCleanup(rollback)
        self.suna = await self.connection.fetchval("SELECT village_id FROM villages.villages WHERE code='suna'")
        self.assertIsNotNone(self.suna)
        self.other = await self.connection.fetchval(
            "INSERT INTO villages.villages(code,name) VALUES($1,'Тест') RETURNING village_id", uuid4().hex
        )

    async def test_database_rejects_suna_in_both_directions_and_on_update(self):
        second = await self.connection.fetchval(
            "INSERT INTO villages.villages(code,name) VALUES($1,'Цель') RETURNING village_id", uuid4().hex
        )
        for source, target in ((self.suna, self.other), (self.other, self.suna)):
            with self.subTest(source=source, target=target), self.assertRaises(asyncpg.CheckViolationError):
                async with self.connection.transaction():
                    await self.connection.execute(
                        "INSERT INTO villages.village_awareness(source_village_id,target_village_id,value) "
                        "VALUES($1,$2,0)",
                        source,
                        target,
                    )
        await self.connection.execute(
            "INSERT INTO villages.village_awareness(source_village_id,target_village_id,value) VALUES($1,$2,4)",
            self.other,
            second,
        )
        with self.assertRaises(asyncpg.CheckViolationError):
            async with self.connection.transaction():
                await self.connection.execute(
                    "UPDATE villages.village_awareness SET target_village_id=$1 WHERE source_village_id=$2",
                    self.suna,
                    self.other,
                )
        self.assertEqual(
            4,
            await self.connection.fetchval(
                "SELECT value FROM villages.village_awareness WHERE source_village_id=$1", self.other
            ),
        )

    async def test_renaming_an_awareness_participant_to_suna_is_rejected(self):
        await self.connection.execute(
            "UPDATE villages.villages SET code=$1 WHERE village_id=$2", uuid4().hex, self.suna
        )
        second = await self.connection.fetchval(
            "INSERT INTO villages.villages(code,name) VALUES($1,'Цель') RETURNING village_id", uuid4().hex
        )
        await self.connection.execute(
            "INSERT INTO villages.village_awareness(source_village_id,target_village_id,value) VALUES($1,$2,0)",
            self.other,
            second,
        )
        with self.assertRaises(asyncpg.CheckViolationError):
            async with self.connection.transaction():
                await self.connection.execute(
                    "UPDATE villages.villages SET code='suna' WHERE village_id=$1", self.other
                )
