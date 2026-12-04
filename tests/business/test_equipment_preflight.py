"""Import checks catch invalid equipment before materializing a character."""

import unittest

import sqlalchemy as sa

from sw_bot.database import models as db
from sw_bot.modules.dossiers.contracts import DossierSnapshot
from sw_bot.modules.dossiers.inventory_preflight import validate_inventory_preflight
from tests.business.storage import SqlManager


class EquipmentPreflightTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)

    def snapshot(self, names):
        return DossierSnapshot.from_dict(
            {
                "schema_version": 2,
                "profile": {"name": "Шиноби"},
                "inventory": [
                    {"key": str(index), "name": name, "quantity": "1", "location": "equipped", "is_container": False}
                    for index, name in enumerate(names)
                ],
            }
        )

    async def test_same_equipment_group_is_checked_without_any_container_profiles(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.ItemTemplate).values(
                    item_template_id=1, code="helmet", name="Шлем", is_wearable=True, equipment_group="helmet"
                )
            )
            connection.execute(
                sa.insert(db.ItemTemplate).values(item_template_id=2, code="cp", name="Шлем ЧП", base_template_id=1)
            )
        async with self.manager.transaction() as connection:
            issues = await validate_inventory_preflight(
                connection, self.snapshot(["Шлем", "Шлем ЧП"]), {}, {"inventory.0.name": 1, "inventory.1.name": 2}
            )
        self.assertEqual(len(issues), 1)
        self.assertIn("inventory.1.location", issues[0])
        self.assertIn("Шлем", issues[0])

    async def test_new_unique_item_needs_an_explicit_wearability_confirmation(self):
        path = "inventory.0.name"
        snapshot = self.snapshot(["Кулон"])
        async with self.manager.transaction() as connection:
            issues = await validate_inventory_preflight(
                connection, snapshot, {path: {"create_new": True, "metadata": {"is_container": False}}}, {path: None}
            )
            confirmed = await validate_inventory_preflight(
                connection,
                snapshot,
                {path: {"create_new": True, "metadata": {"is_container": False, "is_wearable": True}}},
                {path: None},
            )
        self.assertEqual(len(issues), 1)
        self.assertIn("нельзя надеть", issues[0])
        self.assertEqual(confirmed, [])
