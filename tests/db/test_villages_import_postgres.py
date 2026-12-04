"""Real ledger triggers and atomic village import in an explicitly disposable database."""

import os
import unittest
from contextlib import asynccontextmanager
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import create_async_engine

from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.integrations.files.minio import MinioDocumentStore
from sw_bot.modules.villages.import_service import VillageImportConflict, VillageImportService
from tests.business.documents import MemoryDocumentStore
from tests.business.test_villages_import import sample_bundle

DSN = os.getenv("SW_VILLAGES_IMPORT_TEST_DSN")


class SavepointManager:
    def __init__(self, connection):
        self.connection = connection
        self.active = 0

    @asynccontextmanager
    async def transaction(self):
        self.active += 1
        try:
            async with self.connection.begin_nested():
                yield self.connection
        finally:
            self.active -= 1


@unittest.skipUnless(DSN, "requires SW_VILLAGES_IMPORT_TEST_DSN pointing to a disposable migrated database")
class VillageImportPostgresTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        engine = create_async_engine(DSN.replace("postgresql://", "postgresql+asyncpg://", 1))
        self.addAsyncCleanup(engine.dispose)
        self.connection = await engine.connect()
        self.addAsyncCleanup(self.connection.close)
        outer = await self.connection.begin()
        self.addAsyncCleanup(outer.rollback)
        self.manager = SavepointManager(self.connection)
        self.bundle = sample_bundle()
        self.telegram_id = int(uuid4().hex[:12], 16)
        user_id = (
            await self.connection.execute(
                sa.insert(db.TelegramUser)
                .values(telegram_id=self.telegram_id, is_superadmin=True)
                .returning(db.TelegramUser.user_id)
            )
        ).scalar_one()
        # Isolate the fixed source code without modifying the template's original data.
        await self.connection.execute(
            sa.update(db.Village).where(db.Village.code == "konoha").values(code="original_" + uuid4().hex)
        )
        self.village_id = (
            await self.connection.execute(
                sa.insert(db.Village).values(code="konoha", name="Import test").returning(db.Village.village_id)
            )
        ).scalar_one()
        for code in ("iwa", "shiga"):
            if not (
                await self.connection.execute(sa.select(db.Village.village_id).where(db.Village.code == code))
            ).scalar_one_or_none():
                await self.connection.execute(sa.insert(db.Village).values(code=code, name=code))
        self.documents = MemoryDocumentStore()
        if os.getenv("SW_TEST_MINIO_ENDPOINT"):
            self.documents = MinioDocumentStore(
                endpoint=os.environ["SW_TEST_MINIO_ENDPOINT"],
                access_key=os.environ["SW_TEST_MINIO_ACCESS_KEY"],
                secret_key=os.environ["SW_TEST_MINIO_SECRET_KEY"],
                bucket=os.environ["SW_TEST_MINIO_BUCKET"],
                secure=os.getenv("SW_TEST_MINIO_SECURE", "false").lower() == "true",
            )
            self.addAsyncCleanup(self.documents.aclose)
            await self.documents.initialize()
        self.service = VillageImportService(OperationFactory(self.manager), self.documents)
        self.user_id = user_id

    async def plan(self):
        return await self.service.preview(telegram_id=self.telegram_id, bundle=self.bundle)

    async def apply(self, plan):
        return await self.service.apply(
            telegram_id=self.telegram_id, bundle=self.bundle, expected_state=plan["expected_state"]
        )

    async def count(self, model):
        return (
            await self.connection.execute(
                sa.select(sa.func.count()).select_from(model).where(model.village_id == self.village_id)
            )
        ).scalar_one()

    async def test_real_ledger_trigger_import_and_old_token_rerun(self):
        plan = await self.plan()
        self.assertEqual([], plan["conflicts"])
        self.assertTrue((await self.apply(plan))["applied"])
        await self.connection.exec_driver_sql("SET CONSTRAINTS ALL IMMEDIATE")
        self.assertTrue((await self.apply(plan))["already_applied"])
        village = (
            (await self.connection.execute(sa.select(db.Village).where(db.Village.village_id == self.village_id)))
            .mappings()
            .one()
        )
        self.assertEqual(73525, village["budget_ryo"])
        self.assertEqual(
            self.bundle["source_json"].encode(),
            await self.documents.read(village["source_storage_key"], expected_sha256=village["source_sha256"]),
        )
        ledger = (
            (
                await self.connection.execute(
                    sa.select(db.VillageBudgetTransaction).where(
                        db.VillageBudgetTransaction.village_id == self.village_id
                    )
                )
            )
            .mappings()
            .one()
        )
        self.assertEqual(
            (73525, 0, 73525), (ledger["amount_ryo"], ledger["balance_before_ryo"], ledger["balance_after_ryo"])
        )
        self.assertEqual(2, await self.count(db.VillageBuilding))
        self.assertEqual(1, await self.count(db.Team))
        self.assertEqual(1, await self.count(db.VillageDocument))

    async def test_postgres_error_after_writes_rolls_back_everything(self):
        class FailingImport(VillageImportService):
            @staticmethod
            async def _write(connection, *args):
                await VillageImportService._write(connection, *args)
                await connection.exec_driver_sql("SELECT 1/0")

        self.service = FailingImport(OperationFactory(self.manager), self.documents)
        with self.assertRaises(sa.exc.DBAPIError):
            await self.apply(await self.plan())
        for model in (db.VillageBudgetTransaction, db.VillageBuilding, db.Team, db.VillageDocument):
            self.assertEqual(0, await self.count(model))
        village = (
            (await self.connection.execute(sa.select(db.Village).where(db.Village.village_id == self.village_id)))
            .mappings()
            .one()
        )
        self.assertEqual(0, village["budget_ryo"])
        self.assertIsNone(village["import_digest"])

    async def test_wrong_plan_fails_without_writing(self):
        plan = await self.plan()
        plan["expected_state"] = "0" * 64
        with self.assertRaises(VillageImportConflict):
            await self.apply(plan)
        self.assertEqual(0, await self.count(db.VillageBudgetTransaction))


if __name__ == "__main__":
    unittest.main()
