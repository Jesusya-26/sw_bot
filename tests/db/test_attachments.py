"""Durable attachment foreign keys and upload transitions on disposable PostgreSQL."""

# SQLAlchemy's SQL function namespace is generated dynamically.
# pylint: disable=not-callable

import asyncio
import importlib
import os
import unittest
from uuid import uuid4

import asyncpg
import sqlalchemy as sa
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.modules.attachments.service import AttachmentService
from tests.business.documents import MemoryDocumentStore
from tests.services.test_attachments import PNG

REVISION = "sw_bot.database.migrations.versions.2026-10-21_r17023666ca1_attachments"
DSN = os.environ.get("SW_ATTACHMENTS_TEST_URL")


class PostgresManager:  # pylint: disable=too-few-public-methods
    def __init__(self, engine):
        self.engine = engine

    def transaction(self):
        return self.engine.begin()


class AttachmentSchemaTests(unittest.TestCase):
    def test_targets_have_real_foreign_keys_and_idempotency_is_actor_scoped(self):
        table = db.Attachment.__table__
        self.assertEqual("workflow", table.schema)
        self.assertEqual(
            "shinobi.characters.character_id", next(iter(table.c.character_id.foreign_keys)).target_fullname
        )
        self.assertEqual(
            "villages.village_buildings.village_building_id",
            next(iter(table.c.village_building_id.foreign_keys)).target_fullname,
        )
        self.assertTrue(
            any(
                isinstance(constraint, sa.UniqueConstraint)
                and {"actor_user_id", "submission_key"} == {column.name for column in constraint}
                for constraint in table.constraints
            )
        )

    def test_migration_extends_the_current_head(self):
        revision = importlib.import_module(REVISION)
        self.assertEqual("q06f12555b90", revision.down_revision)


@unittest.skipUnless(DSN, "requires disposable SW_ATTACHMENTS_TEST_URL with database creation privileges")
class AttachmentPostgresTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(DSN, database="postgres")
        self.name = "sw_attachments_" + uuid4().hex[:12]
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.url = make_url(DSN).set(drivername="postgresql+asyncpg", database=self.name)

    async def asyncTearDown(self):
        await self.admin.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=$1 AND pid<>pg_backend_pid()",
            self.name,
        )
        await self.admin.execute(f'DROP DATABASE IF EXISTS "{self.name}"')
        await self.admin.close()

    async def upgrade(self, target):
        scripts = ScriptDirectory.from_config(Config("alembic.ini"))
        engine = create_async_engine(self.url)
        try:
            async with engine.connect() as connection:

                def run(sync):
                    context = MigrationContext.configure(sync)
                    # Enum migrations need Alembic to own the transaction for autocommit blocks.
                    with context.begin_transaction(), Operations.context(context):
                        for revision in reversed(list(scripts.walk_revisions("base", target))):
                            revision.module.upgrade()

                await connection.run_sync(run)
        finally:
            await engine.dispose()

    async def test_clean_upgrade_foreign_keys_state_and_main_uniqueness(self):
        await self.upgrade("head")
        connection = await asyncpg.connect(DSN, database=self.name)
        try:
            columns = await connection.fetch(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema='workflow' AND table_name='attachments'"
            )
            self.assertEqual(set(db.Attachment.__table__.c.keys()), {row["column_name"] for row in columns})
            user = await connection.fetchval(
                "INSERT INTO auth.telegram_users(telegram_id) VALUES(111) RETURNING user_id"
            )
            village = await connection.fetchval("SELECT village_id FROM villages.villages WHERE code='konoha'")
            character = await connection.fetchval(
                "INSERT INTO shinobi.characters(user_id,village_id,name,status,is_active) "
                "VALUES($1,$2,'Attachment owner','active',false) RETURNING character_id",
                user,
                village,
            )
            insert = (
                "INSERT INTO workflow.attachments(character_id,actor_user_id,submission_key,"
                "storage_key,sha256,file_name,media_type,byte_size,is_image) "
                "VALUES($1,$2,$3,$4,$5,'photo.png','image/png',10,true) RETURNING attachment_id"
            )
            with self.assertRaises(asyncpg.ForeignKeyViolationError):
                async with connection.transaction():
                    await connection.fetchval(insert, 999999999, user, "invalid", "c" * 32, "d" * 64)
            first = await connection.fetchval(insert, character, user, "first", "a" * 32, "b" * 64)
            second = await connection.fetchval(insert, character, user, "second", "c" * 32, "d" * 64)
            with self.assertRaises(asyncpg.CheckViolationError):
                async with connection.transaction():
                    await connection.execute(
                        "UPDATE workflow.attachments SET is_main=true WHERE attachment_id=$1", first
                    )
            await connection.execute(
                "UPDATE workflow.attachments SET state='ready',is_main=true WHERE attachment_id=$1", first
            )
            with self.assertRaises(asyncpg.UniqueViolationError):
                async with connection.transaction():
                    await connection.execute(
                        "UPDATE workflow.attachments SET state='ready',is_main=true WHERE attachment_id=$1", second
                    )
            await connection.execute(
                "UPDATE workflow.attachments SET state='deleted',is_main=false,deleted_at=now() WHERE attachment_id=$1",
                first,
            )
            for statement in (
                "UPDATE workflow.attachments SET state='ready',deleted_at=NULL WHERE attachment_id=$1",
                "UPDATE workflow.attachments SET storage_key=repeat('e',32) WHERE attachment_id=$1",
                "DELETE FROM workflow.attachments WHERE attachment_id=$1",
            ):
                with self.assertRaises(asyncpg.RaiseError):
                    async with connection.transaction():
                        await connection.execute(statement, first)
        finally:
            await connection.close()

    async def test_upgrade_from_existing_head_keeps_characters_unchanged(self):
        await self.upgrade("q06f12555b90")
        connection = await asyncpg.connect(DSN, database=self.name)
        try:
            before = await connection.fetchval("SELECT count(*) FROM shinobi.characters")
            engine = create_async_engine(self.url)
            try:
                async with engine.begin() as current:

                    def run(sync):
                        with Operations.context(MigrationContext.configure(sync)):
                            importlib.import_module(REVISION).upgrade()

                    await current.run_sync(run)
            finally:
                await engine.dispose()
            self.assertEqual(before, await connection.fetchval("SELECT count(*) FROM shinobi.characters"))
            self.assertEqual(0, await connection.fetchval("SELECT count(*) FROM workflow.attachments"))
        finally:
            await connection.close()

    async def test_concurrent_uploads_serialize_shared_quotas_and_identical_retries(self):
        await self.upgrade("head")
        connection = await asyncpg.connect(DSN, database=self.name)
        try:
            owner = await connection.fetchval(
                "INSERT INTO auth.telegram_users(telegram_id,is_superadmin) VALUES(111,true) RETURNING user_id"
            )
            admin = await connection.fetchval(
                "INSERT INTO auth.telegram_users(telegram_id,is_superadmin) VALUES(222,true) RETURNING user_id"
            )
            village = await connection.fetchval("SELECT village_id FROM villages.villages WHERE code='konoha'")
            character = await connection.fetchval(
                "INSERT INTO shinobi.characters(user_id,village_id,name,status,is_active) "
                "VALUES($1,$2,'Concurrent owner','active',false) RETURNING character_id",
                owner,
                village,
            )
            building_type = await connection.fetchval("SELECT building_type_id FROM villages.building_types LIMIT 1")
            building = await connection.fetchval(
                "INSERT INTO villages.village_buildings(village_id,building_type_id,name,status) "
                "VALUES($1,$2,'Concurrent gallery','active') RETURNING village_building_id",
                village,
                building_type,
            )
            self.assertNotEqual(owner, admin)
        finally:
            await connection.close()
        engine = create_async_engine(self.url)
        store = MemoryDocumentStore()
        service = AttachmentService(OperationFactory(PostgresManager(engine)), store)
        try:
            results = await asyncio.gather(
                *(
                    service.upload(
                        telegram_id=111 if index % 2 else 222,
                        target_kind="building",
                        target_id=building,
                        content=PNG,
                        filename="image.png",
                        submission_key=f"cap-{index}",
                    )
                    for index in range(8)
                ),
                return_exceptions=True,
            )
            self.assertEqual(3, sum(not isinstance(result, Exception) for result in results))
            self.assertTrue(
                all(
                    isinstance(result, ApplicationValidationError)
                    for result in results
                    if isinstance(result, Exception)
                )
            )
            same = await asyncio.gather(
                *(
                    service.upload(
                        telegram_id=111,
                        target_kind="character",
                        target_id=character,
                        content=PNG,
                        filename="image.png",
                        submission_key="same-key",
                    )
                    for _ in range(5)
                )
            )
            self.assertEqual(1, len({result.attachment_id for result in same}))
            self.assertEqual(4, len(store.objects))
            async with engine.begin() as current:
                self.assertEqual(
                    1,
                    (
                        await current.execute(
                            sa.select(sa.func.count())
                            .select_from(db.Attachment)
                            .where(db.Attachment.character_id == character, db.Attachment.is_main.is_(True))
                        )
                    ).scalar_one(),
                )
        finally:
            await engine.dispose()
