"""Characterize ordered effect projection independently of request forms."""

import unittest
from decimal import Decimal

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.application.identity import Actor
from sw_bot.database import models as m
from sw_bot.modules.workflow.apply import apply_effects, inspect_effects, preview_effects
from tests.business.storage import SqlManager


class EffectProjectionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.actor = Actor(2, False, True, frozenset())
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(m.TelegramUser), [{"user_id": 1, "telegram_id": 101}])
            connection.execute(sa.insert(m.Village).values(village_id=7, code="konoha", name="Коноха"))
            connection.execute(sa.insert(m.Character).values(character_id=11, user_id=1, name="Куби"))
            connection.execute(sa.insert(m.CharacterWallet).values(character_id=11, balance_ryo=100))
            connection.execute(
                sa.insert(m.StatType).values(stat_type_id=3, code="strength", name="Сила", kind="talent", sort_order=1)
            )
            connection.execute(
                sa.insert(m.CharacterStat).values(character_id=11, stat_type_id=3, base_value=1, bonus_value=None)
            )
            connection.execute(sa.insert(m.CharacterReputation).values(character_id=11, village_id=7, value="0.125"))
            connection.execute(sa.insert(m.CombatTechnique).values(combat_technique_id=4, name="Буншин"))
            connection.execute(
                sa.insert(m.CharacterCombatTechnique).values(character_id=11, combat_technique_id=4, training_posts=2)
            )

    async def test_mixed_repeated_effects_project_in_submission_order_without_writes(self):
        effects = [
            {"kind": "reputation", "character_id": 11, "village_id": 7, "delta": "0.125"},
            {"kind": "wallet", "character_id": 11, "amount_ryo": 10},
            {"kind": "reputation", "character_id": 11, "village_id": 7, "delta": "-0.5"},
            {"kind": "stat", "character_id": 11, "stat_type_id": 3, "component": "base", "delta": "-0.125"},
            {
                "kind": "technique",
                "character_id": 11,
                "action": "progress",
                "technique_kind": "combat",
                "combat_technique_id": 4,
                "training_posts_delta": 2,
            },
            {
                "kind": "technique",
                "character_id": 11,
                "action": "progress",
                "technique_kind": "combat",
                "combat_technique_id": 4,
                "training_posts_delta": 3,
            },
            {"kind": "wallet", "character_id": 11, "amount_ryo": -15},
        ]
        async with self.manager.transaction() as connection:
            changes = await preview_effects(connection, self.actor, effects)
            self.assertEqual(
                [Decimal("0.25"), 110, Decimal("-0.25"), Decimal("0.875"), 4, 7, 95],
                [change["after"] for change in changes],
            )
            self.assertEqual(4, changes[5]["before"])
            self.assertEqual(100, (await connection.execute(sa.select(m.CharacterWallet.balance_ryo))).scalar_one())
            self.assertEqual(
                2, (await connection.execute(sa.select(m.CharacterCombatTechnique.training_posts))).scalar_one()
            )

    async def test_cumulative_underflow_and_unknown_initial_values_are_rejected(self):
        cases = [
            [{"kind": "wallet", "character_id": 11, "amount_ryo": -60}] * 2,
            [{"kind": "stat", "character_id": 11, "stat_type_id": 3, "component": "base", "delta": "-0.6"}] * 2,
            [{"kind": "stat", "character_id": 11, "stat_type_id": 3, "component": "bonus", "delta": "1"}],
        ]
        for effects in cases:
            with self.subTest(effects=effects), self.assertRaises(ApplicationValidationError):
                async with self.manager.transaction() as connection:
                    await inspect_effects(connection, self.actor, effects)

    async def test_all_effect_kinds_persist_the_same_ordered_changes_as_preview(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(m.Request).values(
                    request_id=20, submitter_user_id=1, request_type="manual_adjustment", submitter_comment="Reward"
                )
            )
            connection.execute(sa.insert(m.ShinobiClass).values(class_id=5, code="medic", name="Медик"))
            connection.execute(sa.insert(m.CharacterClass).values(character_class_id=8, character_id=11, class_id=5))
            connection.execute(
                sa.insert(m.Element).values(element_id=6, code="fire", name="Огонь", kind="basic_element")
            )
            connection.execute(
                sa.insert(m.CharacterFeature).values(
                    feature_id=9, character_id=11, feature_type="injury", name="Рана", description="Старая рана"
                )
            )
        effects = [
            {"kind": "wallet", "character_id": 11, "amount_ryo": 10},
            {"kind": "wallet", "character_id": 11, "amount_ryo": -15},
            {"kind": "stat", "character_id": 11, "stat_type_id": 3, "component": "base", "delta": "0.125"},
            {"kind": "reputation", "character_id": 11, "village_id": 7, "delta": "0.125"},
            {"kind": "class", "character_id": 11, "class_id": 5, "action": "add"},
            {"kind": "class", "character_id": 11, "class_id": 5, "action": "remove", "character_class_id": 8},
            {"kind": "element", "character_id": 11, "element_id": 6, "action": "add"},
            {
                "kind": "feature",
                "character_id": 11,
                "feature_id": 9,
                "action": "update",
                "description": "Зажившая рана",
            },
            {
                "kind": "technique",
                "character_id": 11,
                "action": "progress",
                "technique_kind": "combat",
                "combat_technique_id": 4,
                "training_posts_delta": 2,
            },
        ]
        async with self.manager.transaction() as connection:
            changes = await preview_effects(connection, self.actor, effects)
            await apply_effects(connection, self.actor, 20, effects)
            balances = (
                await connection.execute(
                    sa.select(m.WalletTransaction.balance_before_ryo, m.WalletTransaction.balance_after_ryo).order_by(
                        m.WalletTransaction.wallet_transaction_id
                    )
                )
            ).all()
            self.assertEqual([(100, 110), (110, 95)], list(balances))
            self.assertEqual(
                changes[2]["after"], (await connection.execute(sa.select(m.CharacterStat.base_value))).scalar_one()
            )
            self.assertEqual(
                changes[3]["after"], (await connection.execute(sa.select(m.CharacterReputation.value))).scalar_one()
            )
            self.assertEqual(
                4, (await connection.execute(sa.select(m.CharacterCombatTechnique.training_posts))).scalar_one()
            )
            classes = (
                (
                    await connection.execute(
                        sa.select(m.CharacterClass.is_active).order_by(m.CharacterClass.character_class_id)
                    )
                )
                .scalars()
                .all()
            )
            self.assertEqual([False, True], classes)
            self.assertEqual(
                "approved", (await connection.execute(sa.select(m.CharacterElement.grant_type))).scalar_one()
            )
            self.assertEqual(
                "Зажившая рана", (await connection.execute(sa.select(m.CharacterFeature.description))).scalar_one()
            )

    async def test_failed_projection_records_no_partial_effects(self):
        effects = [
            {"kind": "wallet", "character_id": 11, "amount_ryo": 5},
            {"kind": "stat", "character_id": 11, "stat_type_id": 3, "component": "bonus", "delta": "1"},
        ]
        async with self.manager.transaction() as connection:
            with self.assertRaises(ApplicationValidationError):
                await apply_effects(connection, self.actor, 20, effects)
            self.assertEqual(
                0,
                (await connection.execute(sa.select(sa.func.count()).select_from(m.RequestWalletEffect))).scalar_one(),
            )
            self.assertEqual(
                0, (await connection.execute(sa.select(sa.func.count()).select_from(m.WalletTransaction))).scalar_one()
            )
