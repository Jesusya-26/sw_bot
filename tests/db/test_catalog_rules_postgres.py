"""Exercise derived combat costs and attack-only speed in PostgreSQL itself."""

import os
import unittest
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from sw_bot.database import models as db


@unittest.skipUnless(os.environ.get("SW_TEST_POSTGRES_DSN"), "requires disposable PostgreSQL")
class CatalogRulesPostgresTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        dsn = os.environ["SW_TEST_POSTGRES_DSN"].replace("postgresql://", "postgresql+asyncpg://", 1)
        self.engine = create_async_engine(dsn)
        self.addAsyncCleanup(self.engine.dispose)
        self.connection = await self.engine.connect()
        self.addAsyncCleanup(self.connection.close)
        self.transaction = await self.connection.begin()
        self.addAsyncCleanup(self.transaction.rollback)

    async def technique(self, **fields):
        return (
            (
                await self.connection.execute(
                    sa.insert(db.CombatTechnique).values(name=uuid4().hex, **fields).returning(db.CombatTechnique)
                )
            )
            .mappings()
            .one()
        )

    async def test_every_rank_and_upkeep_rounding_is_enforced_on_direct_sql(self):
        for rank, cost in {"E": 5, "D": 7, "C": 8, "B": 10, "A": 15, "S": 20}.items():
            row = await self.technique(
                rank=rank, technique_type="support", technique_subtype="mode", activation_chakra_cost=999
            )
            self.assertEqual(row["activation_chakra_cost"], cost)
            self.assertEqual(row["maintenance_chakra_cost"], (cost + 1) // 2)
            self.assertIs(row["maintenance_enabled"], False)

    async def test_rank_and_type_changes_recalculate_without_sticky_opt_in(self):
        row = await self.technique(rank="D", technique_type="support", technique_subtype="concealment")
        key = row["combat_technique_id"]
        row = (
            (
                await self.connection.execute(
                    sa.update(db.CombatTechnique)
                    .where(db.CombatTechnique.combat_technique_id == key)
                    .values(rank="A")
                    .returning(db.CombatTechnique)
                )
            )
            .mappings()
            .one()
        )
        self.assertEqual((row["activation_chakra_cost"], row["maintenance_chakra_cost"]), (15, 8))
        row = (
            (
                await self.connection.execute(
                    sa.update(db.CombatTechnique)
                    .where(db.CombatTechnique.combat_technique_id == key)
                    .values(technique_type="special", technique_subtype="medical")
                    .returning(db.CombatTechnique)
                )
            )
            .mappings()
            .one()
        )
        self.assertIsNone(row["maintenance_chakra_cost"])
        row = (
            (
                await self.connection.execute(
                    sa.update(db.CombatTechnique)
                    .where(db.CombatTechnique.combat_technique_id == key)
                    .values(maintenance_enabled=True)
                    .returning(db.CombatTechnique)
                )
            )
            .mappings()
            .one()
        )
        self.assertEqual(row["maintenance_chakra_cost"], 8)

    async def test_speed_requires_explicit_attack_type_and_valid_choice(self):
        for fields in (
            {"attack_speed": "fast"},
            {"technique_type": "defense", "attack_speed": "low"},
            {"technique_type": "attack", "attack_speed": "instant"},
        ):
            async with self.connection.begin_nested() as nested:
                with self.assertRaises(IntegrityError):
                    await self.technique(**fields)
                await nested.rollback()
        valid = await self.technique(rank="B", technique_type="attack", attack_speed="superfast")
        self.assertEqual(valid["attack_speed"], "superfast")

    async def test_manual_upkeep_survives_rank_and_subtype_changes_and_can_be_reset(self):
        row = await self.technique(
            rank="E", technique_type="support", technique_subtype="concealment", maintenance_chakra_cost=1
        )
        key = row["combat_technique_id"]
        self.assertEqual(row["maintenance_cost_override"], 1)
        row = (
            (
                await self.connection.execute(
                    sa.update(db.CombatTechnique)
                    .where(db.CombatTechnique.combat_technique_id == key)
                    .values(maintenance_chakra_cost=3)
                    .returning(db.CombatTechnique)
                )
            )
            .mappings()
            .one()
        )
        self.assertEqual(row["maintenance_cost_override"], 3)
        row = (
            (
                await self.connection.execute(
                    sa.update(db.CombatTechnique)
                    .where(db.CombatTechnique.combat_technique_id == key)
                    .values(maintenance_chakra_cost=1)
                    .returning(db.CombatTechnique)
                )
            )
            .mappings()
            .one()
        )
        row = (
            (
                await self.connection.execute(
                    sa.update(db.CombatTechnique)
                    .where(db.CombatTechnique.combat_technique_id == key)
                    .values(rank="S", technique_subtype="cloning")
                    .returning(db.CombatTechnique)
                )
            )
            .mappings()
            .one()
        )
        self.assertEqual(row["maintenance_chakra_cost"], 1)
        row = (
            (
                await self.connection.execute(
                    sa.update(db.CombatTechnique)
                    .where(db.CombatTechnique.combat_technique_id == key)
                    .values(maintenance_cost_override=None)
                    .returning(db.CombatTechnique)
                )
            )
            .mappings()
            .one()
        )
        self.assertIsNone(row["maintenance_chakra_cost"])
        row = (
            (
                await self.connection.execute(
                    sa.update(db.CombatTechnique)
                    .where(db.CombatTechnique.combat_technique_id == key)
                    .values(maintenance_enabled=True)
                    .returning(db.CombatTechnique)
                )
            )
            .mappings()
            .one()
        )
        self.assertEqual(row["maintenance_chakra_cost"], 10)

    async def test_application_derived_cost_does_not_create_a_manual_override(self):
        row = await self.technique(
            rank="D",
            technique_type="support",
            technique_subtype="mode",
            maintenance_chakra_cost=4,
            maintenance_cost_override=None,
        )
        key = row["combat_technique_id"]
        self.assertIsNone(row["maintenance_cost_override"])
        row = (
            (
                await self.connection.execute(
                    sa.update(db.CombatTechnique)
                    .where(db.CombatTechnique.combat_technique_id == key)
                    .values(rank="A", maintenance_chakra_cost=8)
                    .returning(db.CombatTechnique)
                )
            )
            .mappings()
            .one()
        )
        self.assertIsNone(row["maintenance_cost_override"])
        self.assertEqual(row["maintenance_chakra_cost"], 8)

    async def test_craft_accepts_every_parent_and_control_rejects_non_control_stats(self):
        for parent in ("attack", "defense", "support", "special"):
            row = await self.technique(technique_type=parent, technique_subtype="craft")
            self.assertEqual(row["technique_type"], parent)
        identifier = (
            await self.connection.execute(
                sa.insert(db.StatType)
                .values(code=uuid4().hex, name="Skill", kind="skill", sort_order=2000000000)
                .returning(db.StatType.stat_type_id)
            )
        ).scalar_one()
        async with self.connection.begin_nested() as nested:
            with self.assertRaises(IntegrityError):
                await self.technique(chakra_control_stat_id=identifier)
            await nested.rollback()


if __name__ == "__main__":
    unittest.main()
