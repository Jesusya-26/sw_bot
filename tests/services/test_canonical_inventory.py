"""Accepted equipment uses catalog definitions and retains typed attribution."""

import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

import sqlalchemy as sa

from sw_bot.database import models as db
from sw_bot.modules.characters.inventory_view import load_inventory
from sw_bot.modules.dossiers.inventory_import import materialize_inventory
from tests.business.storage import SqlManager


class CanonicalInventorySchemaTests(unittest.TestCase):
    def test_instances_cannot_override_catalog_definitions(self):
        columns = set(db.InventoryItem.__table__.columns.keys())
        self.assertFalse(columns & {"custom_name", "custom_description", "unit_weight"})
        self.assertIn("retired_at", columns)

    def test_inventory_effect_has_auditable_typed_target(self):
        effect = getattr(db, "RequestInventoryEffect", None)
        self.assertIsNotNone(effect)
        self.assertEqual(
            set(effect.__table__.columns.keys()),
            {
                "effect_id",
                "request_id",
                "character_id",
                "action",
                "inventory_item_id",
                "item_template_id",
                "quantity",
                "changes",
                "expected_state",
                "before_state",
                "after_state",
            },
        )
        self.assertIn("technique_owner_label", db.SealedTechnique.__table__.columns)


class CanonicalInventoryProjectionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(db.TelegramUser).values(user_id=1, telegram_id=100))
            connection.execute(sa.insert(db.Character).values(character_id=1, user_id=1, name="Игрок"))
            connection.execute(
                sa.insert(db.ItemTemplate).values(
                    item_template_id=1,
                    code="kunai",
                    name="Каталожный кунай",
                    description="Каталожное описание",
                    category="weapon",
                    weight=2,
                    is_container=False,
                    is_stackable=True,
                )
            )
            connection.execute(sa.insert(db.CombatTechnique).values(combat_technique_id=1, name="Клинок", rank="B"))

    async def test_materialization_uses_catalog_and_preserves_owner_from_source(self):
        item = {
            "key": "kunai",
            "name": "Личное имя",
            "description": "Владелец техники: Бенико (Нин=4)\nАвтор запечатывания: Куби",
            "unit_weight": "99",
            "parent_key": None,
            "placement_kind": "stored",
            "compartment_index": None,
            "location": "carried",
            "equipment_slot": None,
            "quantity": "1",
            "condition": "good",
            "durability": 75,
            "modifications": [],
            "sealing_profile": None,
            "mount_host": None,
            "sealed_technique": {"technique": "Клинок", "sealed_by": "Куби"},
        }
        async with self.manager.transaction() as connection:
            context = SimpleNamespace(
                connection=connection,
                character_id=1,
                request_id=None,
                feature_ids={},
                references={"inventory.0.name": 1, "inventory.0.sealed_technique.technique": 1},
            )
            await materialize_inventory(context, {"profile": {"name": "Игрок"}, "inventory": [item]})
            result = (await load_inventory(connection, 1))[0]
        self.assertEqual(result["name"], "Каталожный кунай")
        self.assertEqual(result["description"], "Каталожное описание")
        self.assertEqual(result["weight"], 2)
        self.assertNotIn("custom_name", result)
        self.assertEqual(result["durability"], 75)
        self.assertEqual(result["sealed_technique"]["technique_owner_label"], "Бенико (Нин=4)")
        self.assertIsNone(result["sealed_technique"]["sealed_by"])
        self.assertEqual(result["sealed_technique"]["technique_owner_ninjutsu"], 4)

    async def test_retired_receipts_are_hidden_by_default_and_available_explicitly(self):
        self.assertIn("retired_at", db.InventoryItem.__table__.columns)
        async with self.manager.transaction() as connection:
            await connection.execute(
                sa.insert(db.InventoryItem).values(
                    inventory_item_id=1,
                    character_id=1,
                    item_template_id=1,
                    location="carried",
                    quantity=1,
                    retired_at=datetime.now(timezone.utc),
                )
            )
            self.assertEqual(await load_inventory(connection, 1), [])
            receipts = await load_inventory(connection, 1, include_retired=True)
            self.assertEqual(receipts[0]["inventory_item_id"], 1)

    async def test_storage_operation_retains_technique_owner_as_modification_fact(self):
        item = {
            "key": "kunai",
            "name": "Личное имя",
            "description": None,
            "parent_key": None,
            "placement_kind": "stored",
            "compartment_index": None,
            "location": "carried",
            "equipment_slot": None,
            "quantity": "1",
            "condition": "good",
            "durability": None,
            "sealing_profile": None,
            "mount_host": None,
            "sealed_technique": None,
            "modifications": [
                {
                    "name": "Хранилище",
                    "description": "Операция",
                    "modification_type": "seal",
                    "author": "Куби (Нин=3)",
                    "properties": {"source_notes": ["Владелец техники: Бенико (Нин=4)"]},
                }
            ],
        }
        async with self.manager.transaction() as connection:
            context = SimpleNamespace(
                connection=connection,
                character_id=1,
                request_id=None,
                feature_ids={},
                references={"inventory.0.name": 1},
            )
            await materialize_inventory(context, {"profile": {"name": "Игрок"}, "inventory": [item]})
            result = (await load_inventory(connection, 1))[0]
        self.assertEqual(result["modifications"][0]["properties"].get("technique_owner_label"), "Бенико (Нин=4)")
        self.assertEqual(result["modifications"][0]["author_label"], "Куби (Нин=3)")


if __name__ == "__main__":
    unittest.main()
