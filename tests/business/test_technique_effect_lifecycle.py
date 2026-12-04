"""Approved technique changes preserve explicit learning state and transaction boundaries."""

import unittest

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.application.identity import Actor
from sw_bot.database import models as m
from sw_bot.modules.economy.effects import normalize_effects
from sw_bot.modules.workflow.apply import apply_effects, preview_effects
from tests.business.storage import SqlManager


def technique_effect(action, *, technique_kind="combat", technique_id=5, **values):
    return {
        "kind": "technique",
        "character_id": 11,
        "action": action,
        "technique_kind": technique_kind,
        f"{technique_kind}_technique_id": technique_id,
        **values,
    }


class TechniqueEffectLifecycleTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.actor = Actor(2, False, True, frozenset())
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(m.TelegramUser), [{"user_id": 1, "telegram_id": 101}, {"user_id": 2, "telegram_id": 102}]
            )
            connection.execute(sa.insert(m.Character).values(character_id=11, user_id=1, name="Герой"))
            connection.execute(
                sa.insert(m.CombatTechnique),
                [
                    {"combat_technique_id": 4, "name": "Текущая техника"},
                    {"combat_technique_id": 5, "name": "Новая техника"},
                    {"combat_technique_id": 6, "name": "Другая техника"},
                ],
            )
            connection.execute(sa.insert(m.SocialTechnique).values(social_technique_id=7, name="Довод"))
            connection.execute(
                sa.insert(m.CharacterCombatTechnique).values(
                    character_id=11,
                    combat_technique_id=4,
                    status="learning",
                    training_posts=2,
                )
            )
            connection.execute(
                sa.insert(m.Request),
                [
                    {
                        "request_id": 20,
                        "submitter_user_id": 1,
                        "request_type": "manual_adjustment",
                        "submitter_comment": "Награда",
                    },
                    {
                        "request_id": 21,
                        "submitter_user_id": 1,
                        "request_type": "manual_adjustment",
                        "submitter_comment": "Исправление",
                    },
                ],
            )

    async def test_combat_grant_uses_explicit_learning_state_and_initial_posts(self):
        effect = technique_effect("grant", learning_status="learning", initial_training_posts=3)
        async with self.manager.transaction() as connection:
            changes = await preview_effects(connection, self.actor, [effect])
            self.assertIsNone(changes[0]["before"])
            self.assertEqual({"status": "learning", "training_posts": 3}, changes[0]["after"])
            await apply_effects(connection, self.actor, 20, [effect])
            row = (
                (
                    await connection.execute(
                        sa.select(m.CharacterCombatTechnique).where(m.CharacterCombatTechnique.combat_technique_id == 5)
                    )
                )
                .mappings()
                .one()
            )
            self.assertEqual(("learning", 3, 20), (row["status"], row["training_posts"], row["source_request_id"]))
            recorded = (await connection.execute(sa.select(m.RequestTechniqueEffect))).mappings().one()
            self.assertEqual(
                ("grant", "learning", 3),
                (recorded["action"], recorded["learning_status"], recorded["initial_training_posts"]),
            )

    async def test_administrative_grant_defaults_known_but_keeps_unknown_training_count(self):
        async with self.manager.transaction() as connection:
            await apply_effects(connection, self.actor, 20, [technique_effect("grant")])
            row = (
                (
                    await connection.execute(
                        sa.select(m.CharacterCombatTechnique).where(m.CharacterCombatTechnique.combat_technique_id == 5)
                    )
                )
                .mappings()
                .one()
            )
            self.assertEqual("known", row["status"])
            self.assertIsNone(row["training_posts"])

    async def test_social_grant_and_removal_use_the_social_catalog_and_keep_effect_history(self):
        effect = technique_effect("grant", technique_kind="social", technique_id=7, learning_status="learning")
        async with self.manager.transaction() as connection:
            await apply_effects(connection, self.actor, 20, [effect])
            row = (await connection.execute(sa.select(m.CharacterSocialTechnique))).mappings().one()
            self.assertEqual((7, "learning", 20), (row["social_technique_id"], row["status"], row["source_request_id"]))
            removal = technique_effect("remove", technique_kind="social", technique_id=7)
            changes = await preview_effects(connection, self.actor, [removal])
            self.assertEqual({"status": "learning"}, changes[0]["before"])
            self.assertIsNone(changes[0]["after"])
            await apply_effects(connection, self.actor, 21, [removal])
            self.assertEqual(
                0,
                (
                    await connection.execute(sa.select(sa.func.count()).select_from(m.CharacterSocialTechnique))
                ).scalar_one(),
            )
            actions = (
                (
                    await connection.execute(
                        sa.select(m.RequestTechniqueEffect.action).order_by(
                            m.RequestTechniqueEffect.request_technique_effect_id
                        )
                    )
                )
                .scalars()
                .all()
            )
            self.assertEqual(["grant", "remove"], actions)

    async def test_combat_removal_preserves_previous_learning_state_in_preview(self):
        async with self.manager.transaction() as connection:
            effect = technique_effect("remove", technique_id=4)
            changes = await preview_effects(connection, self.actor, [effect])
            self.assertEqual({"status": "learning", "training_posts": 2}, changes[0]["before"])
            self.assertIsNone(changes[0]["after"])
            await apply_effects(connection, self.actor, 20, [effect])
            self.assertEqual(
                0,
                (
                    await connection.execute(sa.select(sa.func.count()).select_from(m.CharacterCombatTechnique))
                ).scalar_one(),
            )

    async def test_duplicate_grant_missing_acquisition_and_missing_definition_fail_before_writes(self):
        effects = [
            technique_effect("grant", technique_id=4),
            technique_effect("remove"),
            technique_effect("grant", technique_id=999),
        ]
        for effect in effects:
            with self.subTest(effect=effect):
                async with self.manager.transaction() as connection:
                    with self.assertRaises(ApplicationValidationError):
                        await apply_effects(connection, self.actor, 20, [effect])
                    self.assertEqual(
                        0,
                        (
                            await connection.execute(sa.select(sa.func.count()).select_from(m.RequestTechniqueEffect))
                        ).scalar_one(),
                    )

    async def test_repeated_progress_remains_cumulative_without_automatically_learning(self):
        effects = [technique_effect("progress", technique_id=4, training_posts_delta=delta) for delta in (2, 100)]
        async with self.manager.transaction() as connection:
            changes = await preview_effects(connection, self.actor, effects)
            self.assertEqual([(2, 4), (4, 104)], [(change["before"], change["after"]) for change in changes])
            await apply_effects(connection, self.actor, 20, effects)
            row = (await connection.execute(sa.select(m.CharacterCombatTechnique))).mappings().one()
            self.assertEqual((104, "learning"), (row["training_posts"], row["status"]))

    async def test_membership_changes_cannot_mix_with_other_changes_for_the_same_technique(self):
        progress = technique_effect("progress", technique_id=4, training_posts_delta=1)
        remove = technique_effect("remove", technique_id=4)
        grant = technique_effect("grant", technique_id=4)
        for effects in (
            [remove, remove],
            [grant, grant],
            [grant, remove],
            [progress, remove],
            [remove, progress],
            [grant, progress],
            [progress, grant],
        ):
            with self.subTest(actions=[effect["action"] for effect in effects]):
                async with self.manager.transaction() as connection:
                    with self.assertRaises(ApplicationValidationError):
                        await preview_effects(connection, self.actor, effects)

    async def test_transaction_rollback_removes_acquisition_and_its_effect(self):
        with self.assertRaisesRegex(RuntimeError, "rollback"):
            async with self.manager.transaction() as connection:
                await apply_effects(connection, self.actor, 20, [technique_effect("grant")])
                raise RuntimeError("rollback")
        async with self.manager.transaction() as connection:
            self.assertEqual(
                0,
                (
                    await connection.execute(sa.select(sa.func.count()).select_from(m.RequestTechniqueEffect))
                ).scalar_one(),
            )
            self.assertEqual(
                [4],
                (await connection.execute(sa.select(m.CharacterCombatTechnique.combat_technique_id))).scalars().all(),
            )

    def test_actions_reject_mismatched_references_and_irrelevant_fields(self):
        cases = [
            technique_effect("grant", social_technique_id=7),
            technique_effect("grant", technique_id=True),
            technique_effect("grant", learning_status="sealed"),
            technique_effect("grant", learning_status=False),
            technique_effect("grant", initial_training_posts=-1),
            technique_effect("grant", initial_training_posts=True),
            technique_effect("grant", initial_training_posts="2"),
            technique_effect("grant", technique_kind="social", technique_id=7, initial_training_posts=0),
            technique_effect("grant", training_posts_delta=1),
            technique_effect("remove", learning_status="known"),
            technique_effect("remove", initial_training_posts=0),
            technique_effect("progress", technique_id=4, training_posts_delta=1, learning_status="known"),
            technique_effect("progress", technique_kind="social", technique_id=7, training_posts_delta=1),
        ]
        for effect in cases:
            with self.subTest(effect=effect), self.assertRaises(ApplicationValidationError):
                normalize_effects([effect])
