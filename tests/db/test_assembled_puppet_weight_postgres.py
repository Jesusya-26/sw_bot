"""Complete puppets use one fixed load at the installed inventory migration head."""

# pylint: disable=too-many-arguments,too-many-public-methods

import os
import secrets
import unittest
from pathlib import Path

import asyncpg
from alembic.config import Config
from alembic.script import ScriptDirectory

DSN = os.environ.get("SW_INVENTORY_TEST_URL")


@unittest.skipUnless(DSN, "requires SW_INVENTORY_TEST_URL pointing to a disposable migrated database")
class AssembledPuppetWeightPostgresTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.connection = await asyncpg.connect(DSN)
        self.addAsyncCleanup(self.connection.close)
        self.transaction = self.connection.transaction()
        await self.transaction.start()
        self.addAsyncCleanup(self.rollback_transaction)
        config = Config(str(Path(__file__).parents[2] / "alembic.ini"))
        self.assertEqual(
            ScriptDirectory.from_config(config).get_current_head(),
            await self.connection.fetchval("SELECT version_num FROM public.alembic_version"),
            "Run Alembic upgrade head before testing the installed migration.",
        )
        user = await self.connection.fetchval(
            "INSERT INTO auth.telegram_users (telegram_id) VALUES ($1) RETURNING user_id", secrets.randbits(50)
        )
        self.owner = await self.connection.fetchval(
            "INSERT INTO shinobi.characters (user_id,name,status) "
            "VALUES ($1,'puppet weight','active') RETURNING character_id",
            user,
        )

    async def rollback_transaction(self):
        await self.transaction.rollback()

    async def item(self, *, weight=1, parent=None, placement="stored", capacity=None, container=False):
        template = await self.connection.fetchval(
            "INSERT INTO inventory.item_templates (code,name,weight,is_container,capacity,is_stackable) "
            "VALUES ($1,'puppet weight fixture',$2,$3,$4,false) RETURNING item_template_id",
            secrets.token_hex(12),
            weight,
            container,
            capacity,
        )
        item = await self.connection.fetchval(
            "INSERT INTO inventory.inventory_items "
            "(character_id,item_template_id,parent_item_id,location,placement_kind) "
            "VALUES ($1,$2,$3,$4,$5) RETURNING inventory_item_id",
            self.owner,
            template,
            parent,
            "carried" if parent is None else None,
            placement,
        )
        return item, template

    async def puppet(self, *, weight=100, parent=None):
        puppet, _ = await self.item(weight=weight, parent=parent, container=True)
        await self.connection.execute("INSERT INTO inventory.puppet_assemblies (inventory_item_id) VALUES ($1)", puppet)
        part = await self.connection.fetchval(
            "INSERT INTO inventory.puppet_parts (puppet_item_id,code,name,part_kind) "
            "VALUES ($1,'body','Body','body') RETURNING puppet_part_id",
            puppet,
        )
        return puppet, part

    async def install(self, puppet, part, *, weight=50):
        component, template = await self.item(weight=weight, parent=puppet, placement="mounted")
        await self.connection.execute(
            "INSERT INTO inventory.puppet_component_profiles (item_template_id,component_kind,slot_cost) "
            "VALUES ($1,'mechanism',2)",
            template,
        )
        await self.connection.execute(
            "INSERT INTO inventory.puppet_installations (puppet_item_id,component_item_id,puppet_part_id) "
            "VALUES ($1,$2,$3)",
            puppet,
            component,
            part,
        )
        return component

    async def load(self, item, *, sealing=False):
        return await self.connection.fetchval("SELECT inventory.inventory_item_load($1,$2)", item, sealing)

    async def validate(self):
        await self.connection.execute("SET CONSTRAINTS ALL IMMEDIATE")
        await self.connection.execute("SET CONSTRAINTS ALL DEFERRED")

    async def test_physical_puppet_does_not_count_installed_component_twice(self):
        puppet, part = await self.puppet()
        await self.install(puppet, part)
        self.assertEqual(100, await self.load(puppet))
        await self.validate()

    async def test_complete_physical_puppet_includes_unknown_equipment_and_contents(self):
        puppet, part = await self.puppet(weight=None)
        await self.install(puppet, part, weight=None)
        await self.item(weight=None, parent=puppet)
        try:
            physical_weight = await self.load(puppet)
        except asyncpg.CheckViolationError as error:
            self.fail(f"Complete puppet must not require equipment or contents weights: {error}")
        self.assertEqual(100, physical_weight)
        await self.validate()

    async def test_puppet_fits_physical_capacity_hundred_but_extra_cargo_does_not(self):
        bag, template = await self.item(weight=0, container=True, capacity=100)
        await self.connection.execute(
            "INSERT INTO inventory.container_profiles (item_template_id,storage_kind) VALUES ($1,'physical')", template
        )
        puppet, part = await self.puppet(parent=bag)
        await self.install(puppet, part)
        self.assertEqual(100, await self.load(bag))
        await self.validate()
        with self.assertRaisesRegex(asyncpg.CheckViolationError, "capacity exceeded"):
            async with self.connection.transaction():
                await self.item(weight=1, parent=bag)
                await self.validate()

    async def test_detached_components_keep_their_own_weight(self):
        for weight in (10, 50):
            with self.subTest(weight=weight):
                component, _ = await self.item(weight=weight)
                self.assertEqual(weight, await self.load(component))
        await self.validate()

    async def test_fixed_physical_puppet_rejects_quantity_other_than_one(self):
        puppet, _ = await self.puppet()
        await self.connection.execute(
            "UPDATE inventory.item_templates SET is_stackable=true WHERE item_template_id="
            "(SELECT item_template_id FROM inventory.inventory_items WHERE inventory_item_id=$1)",
            puppet,
        )
        await self.connection.execute(
            "UPDATE inventory.inventory_items SET quantity=2 WHERE inventory_item_id=$1", puppet
        )
        with self.assertRaisesRegex(asyncpg.CheckViolationError, "must have quantity one"):
            async with self.connection.transaction():
                await self.load(puppet)

    async def test_physical_remains_still_count_template_and_contents(self):
        remains, _ = await self.item(weight=50, container=True)
        await self.connection.execute("UPDATE shinobi.characters SET status='dead' WHERE character_id=$1", self.owner)
        await self.connection.execute(
            "INSERT INTO inventory.character_remains (inventory_item_id,source_character_id) VALUES ($1,$2)",
            remains,
            self.owner,
        )
        await self.item(weight=10, parent=remains)
        self.assertEqual(60, await self.load(remains))
        self.assertEqual(100, await self.load(remains, sealing=True))
        await self.validate()

    async def test_scroll_still_uses_only_shell_weight_with_complete_puppet(self):
        scroll, template = await self.item(weight=10, container=True, capacity=100)
        await self.connection.execute(
            "INSERT INTO inventory.container_profiles (item_template_id,storage_kind,paper_grade) "
            "VALUES ($1,'sealing','medium')",
            template,
        )
        puppet, part = await self.puppet(parent=scroll)
        await self.connection.execute(
            "UPDATE inventory.inventory_items SET placement_kind='sealed' WHERE inventory_item_id=$1", puppet
        )
        await self.connection.execute(
            "INSERT INTO inventory.sealed_items (item_id,container_item_id) VALUES ($1,$2)", puppet, scroll
        )
        await self.install(puppet, part)
        self.assertEqual(100, await self.load(puppet, sealing=True))
        self.assertEqual(10, await self.load(scroll))
        await self.validate()
