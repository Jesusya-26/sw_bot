"""Physical carrying weight at the migrated inventory head, without replacing SQL."""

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
class SealedCarrierWeightPostgresTests(unittest.IsolatedAsyncioTestCase):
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
            "Run Alembic upgrade head before testing; these scenarios exercise the installed migration.",
        )
        self.owner = await self.character()

    async def rollback_transaction(self):
        await self.transaction.rollback()

    async def character(self, status="active"):
        user = await self.connection.fetchval(
            "INSERT INTO auth.telegram_users (telegram_id) VALUES ($1) RETURNING user_id", secrets.randbits(50)
        )
        return await self.connection.fetchval(
            "INSERT INTO shinobi.characters (user_id,name,status) "
            "VALUES ($1,'carrier weight',$2) RETURNING character_id",
            user,
            status,
        )

    async def template(self, *, weight=1, container=False, capacity=None, stackable=False):
        return await self.connection.fetchval(
            "INSERT INTO inventory.item_templates (code,name,weight,is_container,capacity,is_stackable) "
            "VALUES ($1,'carrier fixture',$2,$3,$4,$5) RETURNING item_template_id",
            secrets.token_hex(12),
            weight,
            container,
            capacity,
            stackable,
        )

    async def item(self, template, *, parent=None, sealed=False, quantity=1, owner=None):
        item = await self.connection.fetchval(
            "INSERT INTO inventory.inventory_items "
            "(character_id,item_template_id,parent_item_id,location,placement_kind,quantity) "
            "VALUES ($1,$2,$3,$4,$5,$6) RETURNING inventory_item_id",
            self.owner if owner is None else owner,
            template,
            parent,
            "carried" if parent is None else None,
            "sealed" if sealed else "stored",
            quantity,
        )
        if sealed:
            await self.connection.execute(
                "INSERT INTO inventory.sealed_items (item_id,container_item_id) VALUES ($1,$2)", item, parent
            )
        return item

    async def container(
        self, *, weight=1, capacity=100, sealing=False, parent=None, sealed=False, characters=False, techniques=False
    ):
        template = await self.template(weight=weight, container=True, capacity=capacity)
        await self.connection.execute(
            "INSERT INTO inventory.container_profiles "
            "(item_template_id,storage_kind,paper_grade,allows_characters,allows_techniques,max_technique_rank) "
            "VALUES ($1,$2,$3,$4,$5,$6)",
            template,
            "sealing" if sealing else "physical",
            "medium" if sealing else None,
            characters,
            techniques,
            "S" if techniques else None,
        )
        return await self.item(template, parent=parent, sealed=sealed)

    async def load(self, item, *, sealing=False):
        return await self.connection.fetchval("SELECT inventory.inventory_item_load($1,$2)", item, sealing)

    async def validate(self):
        await self.connection.execute("SET CONSTRAINTS ALL IMMEDIATE")
        await self.connection.execute("SET CONSTRAINTS ALL DEFERRED")

    async def test_filled_medium_scroll_uses_only_its_ten_weight_in_physical_bag(self):
        bag = await self.container(capacity=10)
        scroll = await self.container(weight=10, capacity=100, sealing=True, parent=bag)
        await self.item(await self.template(weight=100), parent=scroll, sealed=True)
        self.assertEqual(10, await self.load(scroll))
        await self.validate()
        with self.assertRaisesRegex(asyncpg.CheckViolationError, "capacity exceeded"):
            async with self.connection.transaction():
                await self.item(await self.template(weight=1), parent=bag)
                await self.validate()

    async def test_unknown_sealed_payload_does_not_require_a_physical_weight(self):
        bag = await self.container(capacity=10)
        scroll = await self.container(weight=10, capacity=None, sealing=True, parent=bag)
        await self.connection.execute(
            "UPDATE inventory.container_profiles SET capacity_mode='unbounded' "
            "WHERE item_template_id=(SELECT item_template_id FROM inventory.inventory_items "
            "WHERE inventory_item_id=$1)",
            scroll,
        )
        await self.item(await self.template(weight=None), parent=scroll, sealed=True)
        try:
            physical_weight = await self.load(scroll)
        except asyncpg.CheckViolationError as error:
            self.fail(f"Sealed payload must not require a physical weight: {error}")
        self.assertEqual(10, physical_weight)
        await self.validate()

    async def test_sealed_person_and_carried_gear_do_not_increase_scroll_weight(self):
        bag = await self.container(capacity=10)
        scroll = await self.container(weight=10, capacity=100, sealing=True, parent=bag, characters=True)
        passenger = await self.character()
        await self.item(await self.template(weight=None), owner=passenger)
        await self.connection.execute(
            "INSERT INTO inventory.contained_characters (character_id,container_item_id,placement_kind) "
            "VALUES ($1,$2,'sealed')",
            passenger,
            scroll,
        )
        self.assertEqual(10, await self.load(scroll))
        await self.validate()

    async def test_prepared_technique_uses_only_the_scroll_weight(self):
        bag = await self.container(capacity=10)
        scroll = await self.container(weight=10, sealing=True, parent=bag, techniques=True)
        technique = await self.connection.fetchval(
            "INSERT INTO shinobi.combat_techniques (name,rank) "
            "VALUES ('Carrier technique','B') RETURNING combat_technique_id"
        )
        await self.connection.execute(
            "INSERT INTO inventory.sealed_techniques (container_item_id,technique_id) VALUES ($1,$2)", scroll, technique
        )
        self.assertEqual(10, await self.load(scroll))
        await self.validate()

    async def test_physical_nesting_still_includes_ordinary_contents(self):
        bag = await self.container(capacity=10)
        pouch = await self.item(await self.template(weight=2, container=True, capacity=10), parent=bag)
        await self.item(await self.template(weight=3, stackable=True), parent=pouch, quantity=3)
        self.assertEqual(11, await self.load(pouch))
        with self.assertRaisesRegex(asyncpg.CheckViolationError, "capacity exceeded"):
            async with self.connection.transaction():
                await self.validate()

    async def test_scroll_inside_a_physical_pouch_does_not_leak_sealed_load(self):
        bag = await self.container(capacity=12)
        pouch = await self.item(await self.template(weight=2, container=True, capacity=10), parent=bag)
        scroll = await self.container(weight=10, sealing=True, parent=pouch)
        await self.item(await self.template(weight=100), parent=scroll, sealed=True)
        self.assertEqual(12, await self.load(pouch))
        await self.validate()

    async def test_scroll_payload_capacity_is_checked_independently(self):
        bag = await self.container(capacity=10)
        scroll = await self.container(weight=10, capacity=10, sealing=True, parent=bag)
        await self.item(await self.template(weight=11), parent=scroll, sealed=True)
        with self.assertRaisesRegex(asyncpg.CheckViolationError, f"container {scroll} compartment 1 capacity exceeded"):
            async with self.connection.transaction():
                await self.validate()

    async def test_profiled_container_inside_scroll_keeps_its_own_capacity(self):
        bag = await self.container(capacity=10)
        scroll = await self.container(weight=10, capacity=100, sealing=True, parent=bag)
        pouch = await self.container(weight=1, capacity=10, parent=scroll, sealed=True)
        await self.item(await self.template(weight=11), parent=pouch)
        with self.assertRaisesRegex(asyncpg.CheckViolationError, f"container {pouch} compartment 1 capacity exceeded"):
            async with self.connection.transaction():
                await self.validate()

    async def test_sealed_puppet_keeps_fixed_hundred_including_unknown_contents(self):
        scroll = await self.container(capacity=100, sealing=True)
        puppet = await self.item(await self.template(weight=None, container=True), parent=scroll, sealed=True)
        await self.connection.execute("INSERT INTO inventory.puppet_assemblies (inventory_item_id) VALUES ($1)", puppet)
        await self.connection.execute(
            "INSERT INTO inventory.puppet_parts (puppet_item_id,code,name,part_kind) VALUES ($1,'body','Body','body')",
            puppet,
        )
        await self.item(await self.template(weight=None), parent=puppet)
        self.assertEqual(100, await self.load(puppet, sealing=True))
        await self.validate()

    async def test_sealed_remains_keep_fixed_hundred_including_unknown_contents(self):
        scroll = await self.container(capacity=100, sealing=True)
        await self.connection.execute(
            "UPDATE inventory.container_profiles SET allows_remains=true "
            "WHERE item_template_id=(SELECT item_template_id FROM inventory.inventory_items "
            "WHERE inventory_item_id=$1)",
            scroll,
        )
        body = await self.item(await self.template(weight=None, container=True), parent=scroll, sealed=True)
        await self.connection.execute(
            "INSERT INTO inventory.character_remains (inventory_item_id,source_character_id) VALUES ($1,$2)",
            body,
            await self.character("dead"),
        )
        await self.item(await self.template(weight=None), parent=body)
        self.assertEqual(100, await self.load(body, sealing=True))
        await self.validate()

    async def test_unknown_scroll_shell_weight_still_blocks_physical_capacity(self):
        bag = await self.container(capacity=10)
        await self.container(weight=None, sealing=True, parent=bag)
        with self.assertRaisesRegex(asyncpg.CheckViolationError, "weight is unknown"):
            async with self.connection.transaction():
                await self.validate()

    async def test_unknown_ordinary_physical_weight_still_blocks_capacity(self):
        bag = await self.container(capacity=10)
        await self.item(await self.template(weight=None), parent=bag)
        with self.assertRaisesRegex(asyncpg.CheckViolationError, "weight is unknown"):
            async with self.connection.transaction():
                await self.validate()

    async def test_sealing_paper_cannot_be_sealed_inside_another_scroll(self):
        outer = await self.container(capacity=100, sealing=True)
        await self.container(weight=10, sealing=True, parent=outer, sealed=True)
        with self.assertRaisesRegex(asyncpg.PostgresError, "item placement violates container capabilities"):
            async with self.connection.transaction():
                await self.validate()
