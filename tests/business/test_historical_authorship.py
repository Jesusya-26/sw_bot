"""Import writers persist independent creator and technique-owner snapshots."""

import unittest
from decimal import Decimal
from types import SimpleNamespace

import sqlalchemy as sa

from sw_bot.database import models as m
from sw_bot.modules.dossiers.approval import ImportContext, _import_inventory
from sw_bot.modules.dossiers.inventory_import import _filling, _modifications
from sw_bot.modules.economy.effect_handlers.inventory import InventoryHandler
from sw_bot.modules.inventory.authorship import snapshot_authorship
from tests.business.test_catalog_batch import CatalogFixture


class HistoricalAuthorshipTests(CatalogFixture, unittest.IsolatedAsyncioTestCase):
    async def test_artisan_preparation_preserves_unregistered_creator_and_historical_ninjutsu(self):
        item = {
            "description": "Владелец техники: Куро (Нин=3)",
            "sealing_profile": None,
            "sealed_technique": {"sealed_by": "Моеру (Нин=3)", "is_artisan_prepared": True},
        }
        async with self.manager.transaction() as connection:
            await _filling(
                ImportContext(
                    connection,
                    9,
                    1,
                    {
                        "inventory.0.sealed_technique.technique": 1,
                        "inventory.0.sealed_technique.sealing_technique": 2,
                    },
                ),
                {"profile": {"name": "Куро"}},
                item,
                1,
                0,
            )
        with self.manager.engine.connect() as connection:
            row = connection.execute(sa.select(m.SealedTechnique)).mappings().one()
        self.assertTrue(row["is_artisan_prepared"])
        self.assertIsNone(row["sealed_by_character_id"])
        self.assertEqual(row["sealed_by_ninjutsu"], Decimal("3"))
        self.assertEqual(row["sealed_by_label"], "Моеру (Нин=3)")
        self.assertEqual(row["sealing_technique_id"], 2)

    async def test_operation_replacement_versions_filling_and_preserves_historical_authorship(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(m.InventoryItem).values(
                    inventory_item_id=1, character_id=9, item_template_id=1, quantity=1, location="carried"
                )
            )
            connection.execute(
                sa.insert(m.SealedTechnique).values(
                    sealed_technique_id=1,
                    container_item_id=1,
                    technique_id=2,
                    sealing_technique_id=3,
                    sealed_by_character_id=9,
                    sealed_by_ninjutsu=3,
                    sealed_by_label="Raw sealer",
                    technique_owner_character_id=7,
                    technique_owner_ninjutsu=4,
                    technique_owner_label="Raw owner",
                    source_feature_id=8,
                    source_request_id=1,
                )
            )
            before = dict(connection.execute(sa.select(m.InventoryItem)).mappings().one())
        before["sealed_technique"] = {"sealed_technique_id": 1, "sealing_technique_id": 3}
        after = {**before, "sealed_technique": {**before["sealed_technique"], "sealing_technique_id": 5}}
        async with self.manager.transaction() as connection:
            await InventoryHandler().apply(
                SimpleNamespace(connection=connection),
                12,
                {
                    "effect": {
                        "action": "update",
                        "inventory_item_id": 1,
                        "character_id": 9,
                        "changes": {"sealing_technique_id": 5},
                    },
                    "before": before,
                    "after": after,
                },
                1,
            )
        with self.manager.engine.connect() as connection:
            rows = (
                connection.execute(sa.select(m.SealedTechnique).order_by(m.SealedTechnique.sealed_technique_id))
                .mappings()
                .all()
            )
        self.assertEqual(len(rows), 2)
        self.assertIsNotNone(rows[0]["consumed_at"])
        self.assertEqual(rows[0]["sealing_technique_id"], 3)
        self.assertIsNone(rows[1]["consumed_at"])
        self.assertEqual(rows[1]["sealing_technique_id"], 5)
        self.assertEqual(rows[1]["sealed_by_ninjutsu"], Decimal("3"))
        self.assertEqual(rows[1]["technique_owner_ninjutsu"], Decimal("4"))
        self.assertEqual(rows[1]["sealed_by_character_id"], 9)
        self.assertEqual(rows[1]["technique_owner_character_id"], 7)
        self.assertEqual(rows[1]["technique_owner_label"], "Raw owner")
        self.assertEqual(rows[1]["sealed_by_label"], "Raw sealer")
        self.assertEqual(rows[1]["source_feature_id"], 8)
        self.assertEqual(rows[1]["source_request_id"], 12)

    async def test_v1_and_v2_preserve_unknown_external_owner_without_inventing_link(self):
        item = {
            "key": "one",
            "parent_key": None,
            "location": "carried",
            "equipment_slot": None,
            "quantity": "1",
            "condition": None,
            "durability": None,
            "modifications": [
                {
                    "name": "Seal",
                    "description": "Владелец техники: Тэтсу (Нин=4)",
                    "modification_type": "seal",
                    "author": "Бэнико (Нин=5)",
                }
            ],
        }
        snapshot = {"profile": {"name": "Куби"}, "inventory": [item]}
        async with self.manager.transaction() as connection:
            context = ImportContext(connection, 9, 1, {"inventory.0.name": 1})
            await _import_inventory(context, snapshot)
            await _modifications(context, snapshot, item, 1, 0)
        with self.manager.engine.connect() as connection:
            rows = connection.execute(sa.select(m.ItemModification)).mappings().all()
            self.assertEqual(len(rows), 2)
            for row in rows:
                self.assertIsNone(row["author_character_id"])
                self.assertIsNone(row["technique_owner_character_id"])
                self.assertEqual(row["author_ninjutsu"], Decimal("5"))
                self.assertEqual(row["technique_owner_ninjutsu"], Decimal("4"))

    async def test_sealed_filling_captures_separate_sealer_and_exact_self_owner(self):
        item = {
            "description": "Владелец техники: Куби (Нин=3)",
            "sealing_profile": None,
            "sealed_technique": {"sealed_by": "Бэнико (Нин=5)", "source_feature_key": None},
        }
        async with self.manager.transaction() as connection:
            await _filling(
                ImportContext(connection, 9, 1, {"inventory.0.sealed_technique.technique": 1}),
                {"profile": {"name": "Куби"}},
                item,
                1,
                0,
            )
        with self.manager.engine.connect() as connection:
            row = connection.execute(sa.select(m.SealedTechnique)).mappings().one()
            self.assertIsNone(row["sealed_by_character_id"])
            self.assertEqual(row["sealed_by_ninjutsu"], Decimal("5"))
            self.assertEqual(row["technique_owner_character_id"], 9)
            self.assertEqual(row["technique_owner_ninjutsu"], Decimal("3"))

    async def test_creation_fallback_is_frozen_even_after_current_stat_changes(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(m.StatType).values(
                    stat_type_id=1, code="ninjutsu", name="Ninjutsu", kind="skill", sort_order=1
                )
            )
            connection.execute(
                sa.insert(m.CharacterStat).values(
                    character_id=9, stat_type_id=1, base_value=3, bonus_value=1, temporary_value=0
                )
            )
        async with self.manager.transaction() as connection:
            character_id, historical = await snapshot_authorship(connection, character_id=9)
            await connection.execute(
                sa.insert(m.ItemModification).values(
                    inventory_item_id=1,
                    modification_type="seal",
                    name="Seal",
                    description="Seal",
                    author_character_id=character_id,
                    author_ninjutsu=historical,
                )
            )
            await connection.execute(sa.update(m.CharacterStat).values(base_value=8))
        with self.manager.engine.connect() as connection:
            self.assertEqual(
                connection.execute(sa.select(m.ItemModification.author_ninjutsu)).scalar_one(), Decimal("4")
            )
