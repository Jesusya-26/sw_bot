"""Deferred equipment guards share the inventory mutex, including direct SQL writes."""

import asyncio
import os
import secrets
import unittest

import asyncpg

from tests.db import test_inventory_postgres as fixture

DSN = os.environ.get("SW_INVENTORY_TEST_URL")


@unittest.skipUnless(DSN, "requires SW_INVENTORY_TEST_URL pointing to a disposable migrated database")
class EquipmentLimitsPostgresTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixture.InventoryPostgresTests.asyncSetUp
    asyncTearDown = fixture.InventoryPostgresTests.asyncTearDown
    character = fixture.InventoryPostgresTests.character
    item = fixture.InventoryPostgresTests.item
    validate = fixture.InventoryPostgresTests.validate
    expect_rejected = fixture.InventoryPostgresTests.expect_rejected

    async def wearable(self, group="helmet", *, base=None):
        item_id, template_id = await self.item()
        await self.connection.execute(
            "UPDATE inventory.item_templates SET is_wearable=$2, equipment_group=$3, "
            "base_template_id=$4 WHERE item_template_id=$1",
            template_id,
            True if base is None else None,
            group,
            base,
        )
        return item_id, template_id

    async def test_different_backpacks_share_one_slot(self):
        first, _ = await self.wearable("backpack")
        second, _ = await self.wearable("backpack")
        await self.connection.execute(
            "UPDATE inventory.inventory_items SET location='equipped' WHERE inventory_item_id=$1", first
        )
        await self.validate()
        await self.expect_rejected(
            "UPDATE inventory.inventory_items SET location='equipped' WHERE inventory_item_id=$1", second
        )

    async def test_variant_inherits_the_helmet_group(self):
        first, base = await self.wearable()
        second, _ = await self.wearable(None, base=base)
        await self.connection.execute(
            "UPDATE inventory.inventory_items SET location='equipped' WHERE inventory_item_id=$1", first
        )
        await self.validate()
        await self.expect_rejected(
            "UPDATE inventory.inventory_items SET location='equipped' WHERE inventory_item_id=$1", second
        )

    async def test_unmarked_item_cannot_be_equipped(self):
        item_id, _ = await self.item()
        await self.expect_rejected(
            "UPDATE inventory.inventory_items SET location='equipped' WHERE inventory_item_id=$1", item_id
        )

    async def test_equipped_stack_is_rejected(self):
        item_id, template_id = await self.wearable(None)
        await self.connection.execute(
            "UPDATE inventory.item_templates SET is_stackable=true WHERE item_template_id=$1", template_id
        )
        await self.expect_rejected(
            "UPDATE inventory.inventory_items SET location='equipped', quantity=2 WHERE inventory_item_id=$1", item_id
        )

    async def test_replacement_is_validated_after_all_updates(self):
        first, _ = await self.wearable()
        second, _ = await self.wearable()
        await self.connection.execute(
            "UPDATE inventory.inventory_items SET location='equipped' WHERE inventory_item_id=$1", first
        )
        await self.validate()
        await self.connection.execute(
            "UPDATE inventory.inventory_items SET location='equipped' WHERE inventory_item_id=$1", second
        )
        await self.connection.execute(
            "UPDATE inventory.inventory_items SET location='storage' WHERE inventory_item_id=$1", first
        )
        await self.validate()

    async def test_catalog_change_cannot_invalidate_worn_items(self):
        first, _ = await self.wearable("helmet")
        second, template_id = await self.wearable("armor")
        await self.connection.execute(
            "UPDATE inventory.inventory_items SET location='equipped' WHERE inventory_item_id=ANY($1::bigint[])",
            [first, second],
        )
        await self.validate()
        await self.expect_rejected(
            "UPDATE inventory.item_templates SET equipment_group='helmet' WHERE item_template_id=$1", template_id
        )


@unittest.skipUnless(DSN, "requires SW_INVENTORY_TEST_URL pointing to a disposable migrated database")
class EquipmentConcurrencyPostgresTests(unittest.IsolatedAsyncioTestCase):
    async def test_concurrent_equipping_commits_only_one_item(self):
        # Separate committed fixtures are required so both transactions see the same character.
        bootstrap = await asyncpg.connect(DSN)
        first = await asyncpg.connect(DSN)
        second = await asyncpg.connect(DSN)
        try:
            user_id = await bootstrap.fetchval(
                "INSERT INTO auth.telegram_users (telegram_id) VALUES ($1) RETURNING user_id", secrets.randbits(50)
            )
            owner = await bootstrap.fetchval(
                "INSERT INTO shinobi.characters (user_id,name,status) VALUES ($1,'equipment concurrency','active') RETURNING character_id",
                user_id,
            )
            ids = []
            for _ in range(2):
                template_id = await bootstrap.fetchval(
                    "INSERT INTO inventory.item_templates (code,name,is_wearable,equipment_group) VALUES ($1,'helmet',true,'helmet') RETURNING item_template_id",
                    secrets.token_hex(12),
                )
                ids.append(
                    await bootstrap.fetchval(
                        "INSERT INTO inventory.inventory_items (character_id,item_template_id,location) VALUES ($1,$2,'storage') RETURNING inventory_item_id",
                        owner,
                        template_id,
                    )
                )
            transaction = first.transaction()
            await transaction.start()
            await first.execute(
                "UPDATE inventory.inventory_items SET location='equipped' WHERE inventory_item_id=$1", ids[0]
            )

            async def compete():
                async with second.transaction():
                    await second.execute(
                        "UPDATE inventory.inventory_items SET location='equipped' WHERE inventory_item_id=$1", ids[1]
                    )

            attempt = asyncio.create_task(compete())
            await transaction.commit()
            with self.assertRaisesRegex(asyncpg.CheckViolationError, "equipment_group_limit"):
                await asyncio.wait_for(attempt, 15)
            self.assertEqual(
                1,
                await bootstrap.fetchval(
                    "SELECT count(*) FROM inventory.inventory_items WHERE character_id=$1 AND location='equipped'",
                    owner,
                ),
            )
        finally:
            await first.close()
            await second.close()
            await bootstrap.close()
