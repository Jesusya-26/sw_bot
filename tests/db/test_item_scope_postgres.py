"""Private definitions cannot leak through direct grants or public variants."""

import os
import unittest

from tests.db import test_inventory_postgres as fixture


@unittest.skipUnless(os.environ.get("SW_INVENTORY_TEST_URL"), "requires an isolated migrated PostgreSQL database")
class ItemScopePostgresTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixture.InventoryPostgresTests.asyncSetUp
    asyncTearDown = fixture.InventoryPostgresTests.asyncTearDown
    character = fixture.InventoryPostgresTests.character
    item = fixture.InventoryPostgresTests.item
    validate = fixture.InventoryPostgresTests.validate
    expect_rejected = fixture.InventoryPostgresTests.expect_rejected

    async def private_item(self):
        item_id, template_id = await self.item()
        await self.connection.execute(
            "UPDATE inventory.item_templates SET catalog_kind='unique', owner_user_id=(SELECT user_id FROM shinobi.characters WHERE character_id=$2) WHERE item_template_id=$1",
            template_id,
            self.owner_id,
        )
        await self.validate()
        return item_id, template_id

    async def test_direct_grant_to_another_owner_is_rejected(self):
        _, template_id = await self.private_item()
        other = await self.character()
        await self.expect_rejected(
            "INSERT INTO inventory.inventory_items (character_id,item_template_id,location) VALUES ($1,$2,'storage')",
            other,
            template_id,
        )

    async def test_public_variant_of_private_definition_is_rejected(self):
        _, template_id = await self.private_item()
        _, public_id = await self.item()
        await self.expect_rejected(
            "UPDATE inventory.item_templates SET base_template_id=$2 WHERE item_template_id=$1", public_id, template_id
        )

    async def test_changing_character_owner_cannot_transfer_unique_inventory(self):
        await self.private_item()
        other = await self.character()
        await self.expect_rejected(
            "UPDATE shinobi.characters SET user_id=(SELECT user_id FROM shinobi.characters WHERE character_id=$2),status='archived',is_active=false WHERE character_id=$1",
            self.owner_id,
            other,
        )
