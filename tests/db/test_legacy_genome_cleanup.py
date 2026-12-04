"""Remove obsolete mixed definitions without reassigning any game references."""

import importlib.util
import os
import unittest
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from sw_bot.database import models as db


@unittest.skipUnless(os.environ.get("SW_TEST_POSTGRES_DSN"), "requires disposable PostgreSQL")
class LegacyGenomeCleanupTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        dsn = os.environ["SW_TEST_POSTGRES_DSN"].replace("postgresql://", "postgresql+asyncpg://", 1)
        self.engine = create_async_engine(dsn)
        self.addAsyncCleanup(self.engine.dispose)
        self.connection = await self.engine.connect()
        self.addAsyncCleanup(self.connection.close)
        transaction = await self.connection.begin()
        self.addAsyncCleanup(transaction.rollback)

    async def run_cleanup(self):
        path = (
            Path(__file__).parents[2]
            / "src/sw_bot/database/migrations/versions/2026-10-20_k40fb7cff634_remove_mixed_genomes.py"
        )
        spec = importlib.util.spec_from_file_location("mixed_genome_cleanup", path)
        revision = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(revision)

        def apply(connection):
            with Operations.context(MigrationContext.configure(connection)):
                revision.upgrade()

        await self.connection.run_sync(apply)

    async def mixed_element(self):
        return (
            await self.connection.execute(
                sa.insert(db.Element)
                .values(code="yoton", name="Йотон (Лава, Резина, Известь)", kind="kekkei_genkai", is_active=False)
                .returning(db.Element.element_id)
            )
        ).scalar_one()

    async def test_unused_generic_and_only_its_binding_are_removed(self):
        element_id = await self.mixed_element()
        source_id = (
            await self.connection.execute(
                sa.insert(db.CatalogSourceDocument)
                .values(source_sha256="a" * 64, payload={})
                .returning(db.CatalogSourceDocument.source_document_id)
            )
        ).scalar_one()
        await self.connection.execute(
            sa.insert(db.LineageCatalogOrigin).values(
                source_document_id=source_id,
                code="yoton",
                element_id=element_id,
                candidate_sha256="b" * 64,
                target_snapshot={},
            )
        )
        await self.run_cleanup()
        await self.run_cleanup()
        self.assertIsNone(
            (
                await self.connection.execute(
                    sa.select(db.Element.element_id).where(db.Element.element_id == element_id)
                )
            ).scalar_one_or_none()
        )
        self.assertIsNone(
            (
                await self.connection.execute(
                    sa.select(db.LineageCatalogOrigin.element_id).where(
                        db.LineageCatalogOrigin.element_id == element_id
                    )
                )
            ).scalar_one_or_none()
        )
        self.assertEqual(
            source_id,
            (
                await self.connection.execute(
                    sa.select(db.CatalogSourceDocument.source_document_id).where(
                        db.CatalogSourceDocument.source_document_id == source_id
                    )
                )
            ).scalar_one(),
        )
        with self.assertRaises(DBAPIError):
            async with self.connection.begin_nested():
                await self.connection.execute(
                    sa.delete(db.CatalogSourceDocument).where(db.CatalogSourceDocument.source_document_id == source_id)
                )

    async def test_referenced_generic_is_not_deleted_or_reassigned(self):
        element_id = await self.mixed_element()
        await self.connection.execute(
            sa.insert(db.StatType).values(
                code="legacy_yoton_control", name="Йотон", kind="chakra_control", element_id=element_id, sort_order=500
            )
        )
        with self.assertRaisesRegex(DBAPIError, "referenced"):
            async with self.connection.begin_nested():
                await self.run_cleanup()
        self.assertEqual(
            element_id,
            (
                await self.connection.execute(
                    sa.select(db.Element.element_id).where(db.Element.element_id == element_id)
                )
            ).scalar_one(),
        )
