"""Validate attribution constraints on an explicitly selected rehearsal database."""

import os
import unittest
from decimal import Decimal
from types import SimpleNamespace

import asyncpg
import sqlalchemy as sa
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from sw_bot.database import models as m
from sw_bot.modules.economy.effect_handlers.inventory import InventoryHandler

DSN = os.environ.get("SW_AUTHORSHIP_TEST_URL")


@unittest.skipUnless(DSN, "requires disposable migrated SW_AUTHORSHIP_TEST_URL with inventory rows")
class HistoricalAuthorshipPostgresTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.connection = await asyncpg.connect(DSN)
        self.transaction = self.connection.transaction()
        await self.transaction.start()
        await self.connection.execute(
            "ALTER TABLE inventory.sealed_techniques DISABLE TRIGGER b_inventory_structure_history"
        )

    async def asyncTearDown(self):
        await self.transaction.rollback()
        await self.connection.close()

    async def test_numeric_bounds_and_real_owner_foreign_keys(self):
        for table, primary_key, actor_stat in (
            ("item_modifications", "item_modification_id", "author_ninjutsu"),
            ("sealed_techniques", "sealed_technique_id", "sealed_by_ninjutsu"),
        ):
            row_id = await self.connection.fetchval(f"SELECT {primary_key} FROM inventory.{table} LIMIT 1")
            self.assertIsNotNone(row_id, "rehearsal must contain attribution history")
            for column in (actor_stat, "technique_owner_ninjutsu"):
                for value in (Decimal("-0.001"), Decimal("10000000")):
                    with self.subTest(table=table, column=column, value=value):
                        with self.assertRaises((asyncpg.CheckViolationError, asyncpg.NumericValueOutOfRangeError)):
                            async with self.connection.transaction():
                                await self.connection.execute(
                                    f"UPDATE inventory.{table} SET {column}=$1 WHERE {primary_key}=$2", value, row_id
                                )
                await self.connection.execute(
                    f"UPDATE inventory.{table} SET {column}=NULL WHERE {primary_key}=$1", row_id
                )
                await self.connection.execute(f"UPDATE inventory.{table} SET {column}=0 WHERE {primary_key}=$1", row_id)
            with self.assertRaises(asyncpg.ForeignKeyViolationError):
                async with self.connection.transaction():
                    await self.connection.execute(
                        f"UPDATE inventory.{table} SET technique_owner_character_id=9223372036854775807 WHERE {primary_key}=$1",
                        row_id,
                    )

    async def test_backfill_preserves_explicit_historical_statistics_without_links(self):
        rows = await self.connection.fetch(
            "SELECT sealed_by_label, sealed_by_ninjutsu FROM inventory.sealed_techniques WHERE sealed_by_label ~* '\\(Нин=3\\)$'"
        )
        self.assertTrue(rows, "rehearsal must contain explicit historical annotations")
        self.assertTrue(all(row["sealed_by_ninjutsu"] == Decimal("3") for row in rows))
        self.assertEqual(
            await self.connection.fetchval(
                "SELECT count(*) FROM inventory.sealed_techniques WHERE technique_owner_character_id IS NOT NULL"
            ),
            0,
        )


@unittest.skipUnless(DSN, "requires disposable migrated SW_AUTHORSHIP_TEST_URL with inventory rows")
class HistoricalVersioningPostgresTests(unittest.IsolatedAsyncioTestCase):
    async def test_replacement_obeys_history_trigger_and_keeps_original_evidence(self):
        engine = create_async_engine(make_url(DSN).set(drivername="postgresql+asyncpg"))
        try:
            async with engine.connect() as connection:
                transaction = await connection.begin()
                try:
                    original = (
                        (
                            await connection.execute(
                                sa.select(m.SealedTechnique).where(m.SealedTechnique.consumed_at.is_(None)).limit(1)
                            )
                        )
                        .mappings()
                        .one()
                    )
                    item = dict(
                        (
                            await connection.execute(
                                sa.select(m.InventoryItem).where(
                                    m.InventoryItem.inventory_item_id == original["container_item_id"]
                                )
                            )
                        )
                        .mappings()
                        .one()
                    )
                    before = {**item, "sealed_technique": dict(original)}
                    after = {**item, "sealed_technique": {**original, "technique_owner_ninjutsu": Decimal("4.125")}}
                    context = SimpleNamespace(connection=connection, projected={})
                    after["sealed_technique"]["sealed_technique_id"] = await InventoryHandler._reserve_filling_id(
                        context
                    )
                    await InventoryHandler().apply(
                        context,
                        original["source_request_id"],
                        {
                            "before": before,
                            "after": after,
                            "effect": {
                                "action": "update",
                                "character_id": item["character_id"],
                                "inventory_item_id": item["inventory_item_id"],
                                "changes": {"technique_owner_ninjutsu": "4.125"},
                            },
                        },
                        1,
                    )
                    await connection.execute(sa.text("SET CONSTRAINTS ALL IMMEDIATE"))
                    history = (
                        (
                            await connection.execute(
                                sa.select(m.SealedTechnique).where(
                                    m.SealedTechnique.sealed_technique_id == original["sealed_technique_id"]
                                )
                            )
                        )
                        .mappings()
                        .one()
                    )
                    active = (
                        (
                            await connection.execute(
                                sa.select(m.SealedTechnique).where(
                                    m.SealedTechnique.container_item_id == item["inventory_item_id"],
                                    m.SealedTechnique.consumed_at.is_(None),
                                )
                            )
                        )
                        .mappings()
                        .one()
                    )
                    self.assertIsNotNone(history["consumed_at"])
                    self.assertEqual(history["technique_owner_ninjutsu"], original["technique_owner_ninjutsu"])
                    self.assertEqual(active["technique_owner_ninjutsu"], Decimal("4.125"))
                    self.assertEqual(active["sealed_by_ninjutsu"], original["sealed_by_ninjutsu"])
                    self.assertEqual(active["technique_owner_label"], original["technique_owner_label"])
                finally:
                    await transaction.rollback()
        finally:
            await engine.dispose()
