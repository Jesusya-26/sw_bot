"""Real PostgreSQL serializes competing grants and rolls their journals back atomically."""

import asyncio
import os
import unittest
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import create_async_engine

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.application.identity import Actor
from sw_bot.database import models as m
from sw_bot.modules.workflow.apply import apply_effects


@unittest.skipUnless(os.environ.get("SW_TEST_POSTGRES_DSN"), "requires a disposable PostgreSQL database")
class PostgresTechniqueEffectTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        dsn = os.environ["SW_TEST_POSTGRES_DSN"].replace("postgresql://", "postgresql+asyncpg://", 1)
        self.engine = create_async_engine(dsn, pool_size=3)
        self.addAsyncCleanup(self.engine.dispose)
        suffix = uuid4().hex[:12]
        async with self.engine.begin() as connection:
            owner = (
                await connection.execute(
                    sa.insert(m.TelegramUser).values(telegram_id=int(suffix, 16)).returning(m.TelegramUser.user_id)
                )
            ).scalar_one()
            admin = (
                await connection.execute(
                    sa.insert(m.TelegramUser)
                    .values(telegram_id=int(suffix, 16) + 1, is_superadmin=True)
                    .returning(m.TelegramUser.user_id)
                )
            ).scalar_one()
            self.actor = Actor(admin, False, True, frozenset())
            village = (
                await connection.execute(
                    sa.insert(m.Village)
                    .values(code=f"tech_{suffix}", name="Деревня техник")
                    .returning(m.Village.village_id)
                )
            ).scalar_one()
            rank = (
                await connection.execute(sa.select(m.Rank.rank_id).order_by(m.Rank.sort_order).limit(1))
            ).scalar_one()
            self.character_id = (
                await connection.execute(
                    sa.insert(m.Character)
                    .values(
                        user_id=owner,
                        village_id=village,
                        rank_id=rank,
                        name="Ученик",
                        status="active",
                        is_active=True,
                    )
                    .returning(m.Character.character_id)
                )
            ).scalar_one()
            self.combat_id = (
                await connection.execute(
                    sa.insert(m.CombatTechnique)
                    .values(name=f"Боевая техника {suffix}")
                    .returning(m.CombatTechnique.combat_technique_id)
                )
            ).scalar_one()
            self.social_id = (
                await connection.execute(
                    sa.insert(m.SocialTechnique)
                    .values(name=f"Социальная техника {suffix}")
                    .returning(m.SocialTechnique.social_technique_id)
                )
            ).scalar_one()
            self.requests = []
            for _ in range(2):
                self.requests.append(
                    (
                        await connection.execute(
                            sa.insert(m.Request)
                            .values(
                                submitter_user_id=owner,
                                subject_character_id=self.character_id,
                                request_type="manual_adjustment",
                                submitter_comment="Выдача техники",
                            )
                            .returning(m.Request.request_id)
                        )
                    ).scalar_one()
                )

    def effect(self, kind="combat"):
        return {
            "kind": "technique",
            "action": "grant",
            "technique_kind": kind,
            "character_id": self.character_id,
            f"{kind}_technique_id": self.combat_id if kind == "combat" else self.social_id,
        }

    async def test_competing_grants_create_one_acquisition_and_one_effect(self):
        async def grant(request_id):
            try:
                async with self.engine.begin() as connection:
                    await apply_effects(connection, self.actor, request_id, [self.effect()])
                return "granted"
            except ApplicationValidationError:
                return "duplicate"

        outcomes = await asyncio.wait_for(asyncio.gather(*(grant(value) for value in self.requests)), timeout=15)
        self.assertCountEqual(["granted", "duplicate"], outcomes)
        async with self.engine.connect() as connection:
            rows = (
                (
                    await connection.execute(
                        sa.select(m.CharacterCombatTechnique).where(
                            m.CharacterCombatTechnique.character_id == self.character_id
                        )
                    )
                )
                .mappings()
                .all()
            )
            self.assertEqual(1, len(rows))
            self.assertEqual("known", rows[0]["status"])
            self.assertIsNone(rows[0]["training_posts"])
            self.assertIn(rows[0]["source_request_id"], self.requests)
            self.assertEqual(
                1,
                (
                    await connection.execute(
                        sa.select(sa.func.count())
                        .select_from(m.RequestTechniqueEffect)
                        .where(m.RequestTechniqueEffect.request_id.in_(self.requests))
                    )
                ).scalar_one(),
            )

    async def test_rollback_reverts_combat_social_and_both_effect_records(self):
        with self.assertRaisesRegex(RuntimeError, "rollback"):
            async with self.engine.begin() as connection:
                await apply_effects(connection, self.actor, self.requests[0], [self.effect(), self.effect("social")])
                raise RuntimeError("rollback")
        async with self.engine.connect() as connection:
            for model in (m.CharacterCombatTechnique, m.CharacterSocialTechnique):
                self.assertEqual(
                    0,
                    (
                        await connection.execute(
                            sa.select(sa.func.count()).select_from(model).where(model.character_id == self.character_id)
                        )
                    ).scalar_one(),
                )
            self.assertEqual(
                0,
                (
                    await connection.execute(
                        sa.select(sa.func.count())
                        .select_from(m.RequestTechniqueEffect)
                        .where(m.RequestTechniqueEffect.request_id == self.requests[0])
                    )
                ).scalar_one(),
            )
