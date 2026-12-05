"""Exercise fresh and existing-head canonical upgrades in isolated database clones."""

import json
import os
import unittest
from uuid import uuid4

import asyncpg
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy.ext.asyncio import create_async_engine

from sw_bot.database import models as db
from tests.db.test_canonical_inventory_migration import load_revision

DSN = os.environ.get("SW_INVENTORY_TEST_URL")
TEMPLATE = os.environ.get("SW_CANONICAL_UPGRADE_TEMPLATE", "sw_menu_workflow_clean_20261020")


@unittest.skipUnless(DSN, "requires disposable SW_INVENTORY_TEST_URL and database creation privileges")
class CanonicalInventoryUpgradePostgresTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(DSN, database="postgres")
        self.name = "sw_canonical_upgrade_" + uuid4().hex[:12]

    async def asyncTearDown(self):
        await self.admin.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=$1 AND pid<>pg_backend_pid()",
            self.name,
        )
        await self.admin.execute(f'DROP DATABASE IF EXISTS "{self.name}"')
        await self.admin.close()

    def engine(self):
        from sqlalchemy.engine import make_url

        return create_async_engine(make_url(DSN).set(drivername="postgresql+asyncpg", database=self.name))

    async def upgrade(self, module):
        engine = self.engine()
        try:
            async with engine.connect() as connection:

                def run(sync):
                    context = MigrationContext.configure(sync)
                    with context.begin_transaction(), Operations.context(context):
                        module.upgrade()

                await connection.run_sync(run)
        finally:
            await engine.dispose()

    async def test_existing_head_upgrade_preserves_attribution_and_catalog_measurements(self):
        if not await self.admin.fetchval("SELECT 1 FROM pg_database WHERE datname=$1", TEMPLATE):
            self.skipTest("requires an existing-head migration template")
        if not TEMPLATE.replace("_", "").isalnum():
            raise ValueError("invalid test template name")
        await self.admin.execute(f'CREATE DATABASE "{self.name}" TEMPLATE "{TEMPLATE}"')
        connection = await asyncpg.connect(DSN, database=self.name)
        try:
            user = await connection.fetchval(
                "INSERT INTO auth.telegram_users(telegram_id) VALUES (9988776655) RETURNING user_id"
            )
            owner = await connection.fetchval(
                "INSERT INTO shinobi.characters(user_id,name) VALUES ($1,'upgrade owner') RETURNING character_id", user
            )
            template = await connection.fetchval(
                "INSERT INTO inventory.item_templates(code,name,weight,is_stackable,is_container,capacity) "
                "VALUES ('canonical-upgrade','Catalog',2,false,true,10) RETURNING item_template_id"
            )
            await connection.execute(
                "INSERT INTO inventory.container_profiles(item_template_id,storage_kind,paper_grade,allows_techniques,max_technique_rank) VALUES ($1,'sealing','large',true,'S')",
                template,
            )
            item = await connection.fetchval(
                "INSERT INTO inventory.inventory_items(character_id,item_template_id,location,custom_name,custom_description,unit_weight,durability) "
                "VALUES ($1,$2,'carried','Override',$3,99,65) RETURNING inventory_item_id",
                owner,
                template,
                "Владелец запечатанной техники: Бенико (Нин=4)\nАвтор запечатывания: Куби (Нин=3)",
            )
            technique = await connection.fetchval(
                "INSERT INTO shinobi.combat_techniques(name,rank) VALUES ('Payload','B') RETURNING combat_technique_id"
            )
            filling = await connection.fetchval(
                "INSERT INTO inventory.sealed_techniques(container_item_id,technique_id,sealed_by_label) VALUES ($1,$2,'Куби') RETURNING sealed_technique_id",
                item,
                technique,
            )
            modification = await connection.fetchval(
                "INSERT INTO inventory.item_modifications(inventory_item_id,modification_type,name,description,properties) "
                "VALUES ($1,'seal','Operation','Retain attribution',$2) RETURNING item_modification_id",
                item,
                json.dumps({"source_notes": ["Владелец техники: Бенико (Нин=4)"]}),
            )
            await connection.execute("SELECT inventory.validate_structure()")
        finally:
            await connection.close()
        await self.upgrade(load_revision())
        scripts = ScriptDirectory.from_config(Config("alembic.ini"))
        for revision in reversed(list(scripts.iterate_revisions("head", load_revision().revision))):
            await self.upgrade(revision.module)
        connection = await asyncpg.connect(DSN, database=self.name)
        try:
            row = await connection.fetchrow(
                "SELECT * FROM inventory.sealed_techniques WHERE sealed_technique_id=$1", filling
            )
            self.assertEqual(row["technique_owner_label"], "Бенико (Нин=4)")
            self.assertEqual(row["sealed_by_label"], "Куби (Нин=3)")
            self.assertEqual(row["sealed_by_ninjutsu"], 3)
            self.assertEqual(row["technique_owner_ninjutsu"], 4)
            self.assertIsNone(row["technique_owner_character_id"])
            self.assertEqual(row["technique_id"], technique)
            self.assertIsNone(row["consumed_at"])
            facts = await connection.fetchval(
                "SELECT properties FROM inventory.item_modifications WHERE item_modification_id=$1", modification
            )
            self.assertEqual(json.loads(facts).get("technique_owner_label"), "Бенико (Нин=4)")
            self.assertEqual(await connection.fetchval("SELECT inventory.inventory_item_load($1,false)", item), 2)
            self.assertEqual(
                await connection.fetchval(
                    "SELECT durability FROM inventory.inventory_items WHERE inventory_item_id=$1", item
                ),
                65,
            )
            for model in (db.InventoryItem, db.SealedTechnique, db.RequestInventoryEffect):
                table = model.__table__
                columns = await connection.fetch(
                    "SELECT column_name FROM information_schema.columns WHERE table_schema=$1 AND table_name=$2",
                    table.schema,
                    table.name,
                )
                self.assertEqual({row["column_name"] for row in columns}, set(table.columns.keys()))
            functions = await connection.fetch(
                "SELECT pg_get_functiondef(p.oid) AS definition FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='inventory'"
            )
            self.assertFalse(any("unit_weight" in row["definition"] for row in functions))
        finally:
            await connection.close()

    async def test_clean_upgrade_reaches_canonical_schema(self):
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        scripts = ScriptDirectory.from_config(Config("alembic.ini"))
        for revision in reversed(list(scripts.walk_revisions("base", "head"))):
            await self.upgrade(revision.module)
        connection = await asyncpg.connect(DSN, database=self.name)
        try:
            self.assertEqual(await connection.fetchval("SELECT count(*) FROM inventory.active_inventory_items"), 0)
            self.assertIsNotNone(await connection.fetchval("SELECT to_regclass('workflow.request_inventory_effects')"))
        finally:
            await connection.close()


if __name__ == "__main__":
    unittest.main()
