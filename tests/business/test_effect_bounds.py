"""Reject projected values that cannot fit the accepted PostgreSQL columns."""

import unittest
from decimal import Decimal

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.database import models as db
from sw_bot.modules.workflow.proposals import project_proposal
from tests.business import test_workflow as workflow_fixture


class EffectBoundsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        workflow_fixture.WorkflowTests.setUp(self)
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.StatType).values(
                    stat_type_id=1, code="agility", name="Ловкость", kind="talent", sort_order=1
                )
            )
            connection.execute(
                sa.insert(db.CharacterStat).values(
                    character_id=11, stat_type_id=1, base_value=60, bonus_value=0, temporary_value=0
                )
            )
            connection.execute(sa.insert(db.CombatTechnique).values(combat_technique_id=1, name="Нити чакры", rank="E"))
            connection.execute(
                sa.insert(db.CharacterCombatTechnique).values(
                    character_id=11, combat_technique_id=1, status="learning", training_posts=2
                )
            )

    async def project(self, effects):
        async with self.operations.by_telegram_id(101) as operation:
            return await project_proposal(operation.connection, operation.actor, 11, effects)

    @staticmethod
    def stat(delta, component="base"):
        return {"kind": "stat", "character_id": 11, "stat_type_id": 1, "component": component, "delta": delta}

    @staticmethod
    def progress(delta):
        return {
            "kind": "technique",
            "character_id": 11,
            "technique_kind": "combat",
            "combat_technique_id": 1,
            "action": "progress",
            "training_posts_delta": delta,
        }

    async def test_accumulated_stat_effects_reject_positive_component_overflow(self):
        for component, first in (("base", "999999939"), ("bonus", "999999999"), ("temporary", "999999999")):
            with self.subTest(component=component):
                with self.assertRaises(ApplicationValidationError) as caught:
                    await self.project([self.stat(first, component), self.stat("1", component)])
                self.assertIn("999999999.999", caught.exception.public_message)
        with self.manager.engine.connect() as connection:
            current = connection.execute(sa.select(db.CharacterStat)).mappings().one()
            self.assertEqual(
                (Decimal(60), Decimal(0), Decimal(0)),
                (
                    current["base_value"],
                    current["bonus_value"],
                    current["temporary_value"],
                ),
            )

    async def test_accumulated_temporary_penalties_reject_negative_component_overflow(self):
        with self.assertRaises(ApplicationValidationError) as caught:
            await self.project([self.stat("-999999999", "temporary"), self.stat("-1", "temporary")])
        self.assertIn("-999999999.999", caught.exception.public_message)

    async def test_largest_representable_signed_stat_values_remain_valid(self):
        for value in ("999999999.999", "-999999999.999"):
            with self.subTest(value=value):
                _, changes = await self.project([self.stat(value, "temporary")])
                self.assertEqual(Decimal(value), changes[0]["after"])

    async def test_accumulated_training_progress_rejects_integer_overflow(self):
        with self.assertRaises(ApplicationValidationError) as caught:
            await self.project([self.progress(2**31 - 4), self.progress(2)])
        self.assertIn("2 147 483 647", caught.exception.public_message)

    async def test_largest_representable_training_total_remains_valid(self):
        _, changes = await self.project([self.progress(2**31 - 4), self.progress(1)])
        self.assertEqual(2**31 - 1, changes[-1]["after"])

    async def test_granted_training_total_cannot_exceed_integer_storage(self):
        with self.manager.engine.begin() as connection:
            connection.execute(sa.delete(db.CharacterCombatTechnique))
        with self.assertRaises(ApplicationValidationError) as caught:
            await self.project(
                [
                    {
                        "kind": "technique",
                        "character_id": 11,
                        "technique_kind": "combat",
                        "combat_technique_id": 1,
                        "action": "grant",
                        "learning_status": "learning",
                        "initial_training_posts": 2**31,
                    }
                ]
            )
        self.assertIn("2 147 483 647", caught.exception.public_message)
