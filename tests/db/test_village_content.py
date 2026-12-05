"""Village content schema and optional upgrades on private PostgreSQL clones."""

import importlib
import io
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

from sw_bot.database import models as db

REVISION = "sw_bot.database.migrations.versions.2026-10-21_o84df1033978_village_content"
DSN = os.environ.get("SW_VILLAGES_TEST_URL")
TEMPLATE = os.environ.get("SW_VILLAGES_UPGRADE_TEMPLATE", "sw_menu_workflow_clean_20261020")


class VillageContentSchemaTests(unittest.TestCase):
    def test_nullable_unknowns_and_text_content_are_registered(self):
        for name in ("budget_confirmed_at", "base_farms", "base_mines", "imported_at"):
            self.assertTrue(db.Village.__table__.c[name].nullable)
        for model, name in (
            (db.VillageBuilding, "description"),
            (db.Team, "description"),
            (db.VillageDocument, "body"),
        ):
            self.assertIsInstance(model.__table__.c[name].type, sa.Text)
        self.assertEqual("true", str(db.Village.__table__.c.budget_enabled.server_default.arg))
        self.assertEqual("false", str(db.VillageBuilding.__table__.c.is_complex.server_default.arg))

    def test_revision_renders_new_schema_and_preserves_unknown_values(self):
        revision = importlib.import_module(REVISION)
        self.assertEqual("n73ce0f22867", revision.down_revision)
        output = io.StringIO()
        context = MigrationContext.configure(
            dialect_name="postgresql", opts={"as_sql": True, "literal_binds": True, "output_buffer": output}
        )
        with Operations.context(context):
            revision.upgrade()
        sql = output.getvalue()
        self.assertIn("CREATE TABLE villages.village_documents", sql)
        self.assertIn("village_buildings_parent_same_village_fk", sql)
        self.assertIn("WHERE code IN ('suna','shiga')", sql)
        self.assertNotIn("SET base_farms=0", sql)
        self.assertNotIn("SET budget_confirmed_at", sql)


@unittest.skipUnless(DSN, "requires disposable SW_VILLAGES_TEST_URL with database creation privileges")
class VillageContentPostgresTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(DSN, database="postgres")
        self.name = "sw_villages_schema_" + uuid4().hex[:12]

    async def asyncTearDown(self):
        await self.admin.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=$1 AND pid<>pg_backend_pid()",
            self.name,
        )
        await self.admin.execute(f'DROP DATABASE IF EXISTS "{self.name}"')
        await self.admin.close()

    async def upgrade(self, revisions):
        engine = create_async_engine(make_url(DSN).set(drivername="postgresql+asyncpg", database=self.name))
        try:
            async with engine.connect() as connection:

                def run(sync):
                    context = MigrationContext.configure(sync)
                    with context.begin_transaction(), Operations.context(context):
                        for revision in revisions:
                            revision.module.upgrade()

                await connection.run_sync(run)
        finally:
            await engine.dispose()

    async def assert_schema(self):
        connection = await asyncpg.connect(DSN, database=self.name)
        try:
            for model in (db.Village, db.VillageBuilding, db.Team, db.VillageDocument):
                table = model.__table__
                columns = await connection.fetch(
                    "SELECT column_name FROM information_schema.columns WHERE table_schema=$1 AND table_name=$2",
                    table.schema,
                    table.name,
                )
                self.assertEqual(set(table.c.keys()), {row["column_name"] for row in columns})
            rows = await connection.fetch(
                "SELECT code,budget_enabled,buildings_enabled,budget_confirmed_at,base_farms,base_mines "
                "FROM villages.villages WHERE code IN ('suna','shiga')"
            )
            self.assertEqual(2, len(rows))
            for row in rows:
                self.assertEqual((False, False, None, None, None), tuple(row)[1:])
            self.assertEqual(
                3,
                await connection.fetchval(
                    "SELECT count(*) FROM villages.building_types WHERE code IN ('industrial','special','complex')"
                ),
            )
            villages = [
                await connection.fetchval(
                    "INSERT INTO villages.villages(code,name) VALUES($1,'Test') RETURNING village_id", uuid4().hex
                )
                for _ in range(2)
            ]
            kind = await connection.fetchval(
                "SELECT building_type_id FROM villages.building_types WHERE code='complex'"
            )
            parent = await connection.fetchval(
                "INSERT INTO villages.village_buildings(village_id,building_type_id,name,is_complex) "
                "VALUES($1,$2,'Parent',true) RETURNING village_building_id",
                villages[0],
                kind,
            )
            with self.assertRaises(asyncpg.ForeignKeyViolationError):
                async with connection.transaction():
                    await connection.execute(
                        "INSERT INTO villages.village_buildings(village_id,building_type_id,name,parent_building_id) "
                        "VALUES($1,$2,'Foreign',$3)",
                        villages[1],
                        kind,
                        parent,
                    )
            await connection.execute(
                "INSERT INTO villages.village_buildings"
                "(village_id,building_type_id,name,parent_building_id,import_key) VALUES($1,$2,'Child',$3,'child')",
                villages[0],
                kind,
                parent,
            )
            with self.assertRaises(asyncpg.UniqueViolationError):
                async with connection.transaction():
                    await connection.execute(
                        "INSERT INTO villages.village_buildings(village_id,building_type_id,name,import_key) "
                        "VALUES($1,$2,'Duplicate','child')",
                        villages[0],
                        kind,
                    )
        finally:
            await connection.close()

    async def test_clean_upgrade(self):
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        scripts = ScriptDirectory.from_config(Config("alembic.ini"))
        await self.upgrade(reversed(list(scripts.walk_revisions("base", "head"))))
        await self.assert_schema()

    async def test_existing_m62_upgrade(self):
        if not await self.admin.fetchval("SELECT 1 FROM pg_database WHERE datname=$1", TEMPLATE):
            self.skipTest("requires existing m62 migration template")
        if not TEMPLATE.replace("_", "").isalnum():
            raise ValueError("invalid template name")
        await self.admin.execute(f'CREATE DATABASE "{self.name}" TEMPLATE "{TEMPLATE}"')
        scripts = ScriptDirectory.from_config(Config("alembic.ini"))
        revisions = [
            revision
            for revision in scripts.walk_revisions("m62bd9e11756", "head")
            if revision.revision != "m62bd9e11756"
        ]
        await self.upgrade(reversed(revisions))
        await self.assert_schema()
