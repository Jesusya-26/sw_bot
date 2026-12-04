"""Read-side capabilities preserve catalog identity and typed payload boundaries."""

import unittest

import sqlalchemy as sa

from sw_bot.database import models as db
from sw_bot.modules.characters.inventory_view import load_inventory
from tests.business.storage import SqlManager


class InventoryProjectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_personal_profile_mount_budget_and_payload_are_projected_by_name(self):
        manager = SqlManager()
        self.addCleanup(manager.engine.dispose)
        async with manager.transaction() as connection:
            await connection.execute(sa.insert(db.TelegramUser).values(user_id=1, telegram_id=100))
            await connection.execute(sa.insert(db.Character).values(character_id=1, user_id=1, name="Герой"))
            await connection.execute(
                sa.insert(db.CharacterFeature).values(
                    feature_id=1, character_id=1, name="Талант", feature_type="unique_talent", description="Описание"
                )
            )
            await connection.execute(
                sa.insert(db.CombatTechnique).values(combat_technique_id=1, name="Вспышка", rank="C")
            )
            await connection.execute(
                sa.insert(db.ItemTemplate).values(
                    item_template_id=1, code="kunai", name="Кунай", category="weapon", is_container=False, weight=1
                )
            )
            await connection.execute(
                sa.insert(db.ItemTemplate).values(
                    item_template_id=2,
                    code="launcher",
                    name="Механизм",
                    category="tool",
                    is_container=True,
                    capacity=10,
                )
            )
            await connection.execute(
                sa.insert(db.PuppetComponentProfile).values(item_template_id=2, component_kind="mechanism", slot_cost=1)
            )
            await connection.execute(
                sa.insert(db.InventoryItem).values(
                    inventory_item_id=1,
                    character_id=1,
                    item_template_id=1,
                    quantity=1,
                    location="carried",
                )
            )
            await connection.execute(
                sa.insert(db.InventoryItem).values(
                    inventory_item_id=2,
                    character_id=1,
                    item_template_id=2,
                    quantity=1,
                    parent_item_id=1,
                    location=None,
                    placement_kind="mounted",
                )
            )
            await connection.execute(
                sa.insert(db.InstanceSealingProfile).values(
                    inventory_item_id=1,
                    source_feature_id=1,
                    allowed_character_id=1,
                    carrier_size_class="small",
                    equivalent_paper_grade="sheet",
                    allows_techniques=True,
                    max_technique_rank="C",
                    capacity=10,
                )
            )
            await connection.execute(sa.insert(db.ItemMountHost).values(inventory_item_id=1, slot_capacity=2))
            await connection.execute(sa.insert(db.ItemMountInstallation).values(host_item_id=1, component_item_id=2))
            await connection.execute(
                sa.insert(db.SealedTechnique).values(container_item_id=1, technique_id=1, sealed_by_character_id=1)
            )
            items = await load_inventory(connection, 1)
        self.assertEqual(items[0]["catalog_name"], "Кунай")
        self.assertFalse(items[0]["is_container"])
        self.assertEqual(items[0]["weight"], 1)
        self.assertEqual(items[0]["catalog_weight"], 1)
        self.assertEqual(items[0]["sealing_profile"]["source_feature_name"], "Талант")
        self.assertEqual(items[0]["sealing_profile"]["allowed_character_name"], "Герой")
        self.assertEqual(items[0]["mount_host"]["slots_used"], 1)
        self.assertEqual(items[1]["installation"]["slot_cost"], 1)
        self.assertEqual(items[0]["sealed_technique"]["technique"]["name"], "Вспышка")
        self.assertEqual(items[0]["sealed_technique"]["sealed_by"], "Герой")


if __name__ == "__main__":
    unittest.main()
