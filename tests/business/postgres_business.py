"""Run against an explicitly configured disposable PostgreSQL database."""

import asyncio
import os
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import create_async_engine

from sw_bot.application.errors import ConflictError
from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as m
from sw_bot.modules.dossiers.service import DossierImportService
from sw_bot.modules.identity.service import IdentityService
from sw_bot.modules.workflow.service import WorkflowService
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business.documents import MemoryDocumentStore
from tests.business.registration import approve_registration


class EngineManager:
    def __init__(self, engine):
        self.engine = engine

    @asynccontextmanager
    async def transaction(self):
        async with self.engine.begin() as connection:
            yield connection


@unittest.skipUnless(os.environ.get("SW_TEST_POSTGRES_DSN"), "requires a disposable PostgreSQL database")
class PostgresBusinessTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        dsn = os.environ["SW_TEST_POSTGRES_DSN"].replace("postgresql://", "postgresql+asyncpg://", 1)
        self.engine = create_async_engine(dsn, pool_size=5)
        self.addAsyncCleanup(self.engine.dispose)
        self.operations = OperationFactory(EngineManager(self.engine))
        self.identity = IdentityService(self.operations)
        self.workflow = WorkflowService(self.operations)
        self.suffix = uuid4().hex[:12]
        self.player_tg = int(uuid4().hex[:12], 16)
        self.admin_tg = self.player_tg + 1
        self.super_tg = self.player_tg + 2
        self.player = await self.identity.ensure_user(telegram_id=self.player_tg)
        self.admin = await self.identity.ensure_user(telegram_id=self.admin_tg)
        self.superadmin = await self.identity.ensure_user(telegram_id=self.super_tg)
        async with self.engine.begin() as conn:
            self.village = (
                await conn.execute(
                    sa.insert(m.Village)
                    .values(code=f"biz_{self.suffix}", name=f"Деревня {self.suffix}")
                    .returning(m.Village.village_id)
                )
            ).scalar_one()
            self.rank = (
                await conn.execute(sa.select(m.Rank.rank_id).order_by(m.Rank.sort_order).limit(1))
            ).scalar_one()
            await conn.execute(sa.insert(m.VillageAdmin).values(user_id=self.admin.user_id, village_id=self.village))
            await conn.execute(
                sa.update(m.TelegramUser)
                .where(m.TelegramUser.user_id == self.superadmin.user_id)
                .values(is_superadmin=True)
            )
            self.character = (
                await conn.execute(
                    sa.insert(m.Character)
                    .values(
                        user_id=self.player.user_id,
                        name=f"Герой {self.suffix}",
                        village_id=self.village,
                        rank_id=self.rank,
                        status="active",
                        is_active=True,
                    )
                    .returning(m.Character.character_id)
                )
            ).scalar_one()

    async def test_concurrent_approval_applies_post_and_wallet_once(self):
        async with self.engine.begin() as conn:
            await conn.execute(sa.insert(m.CharacterWallet).values(character_id=self.character, balance_ryo=0))
        request = await self.workflow.submit_post(
            telegram_id=self.player_tg,
            character_id=self.character,
            url=f"https://example.org/{self.suffix}",
            post_type="solo",
            submission_key=f"post_{self.suffix}",
        )
        review = await self.workflow.save_review_draft(
            telegram_id=self.admin_tg,
            request_id=request.request_id,
            effects=[{"kind": "wallet", "character_id": self.character, "amount_ryo": 50}],
        )
        results = await asyncio.wait_for(
            asyncio.gather(
                *[
                    self.workflow.approve_request(
                        telegram_id=self.admin_tg, request_id=request.request_id, expected_revision=review.revision
                    )
                    for _ in range(2)
                ]
            ),
            timeout=15,
        )
        self.assertEqual(["approved", "approved"], [result.status for result in results])
        async with self.engine.connect() as conn:
            self.assertEqual(
                50,
                (
                    await conn.execute(
                        sa.select(m.CharacterWallet.balance_ryo).where(m.CharacterWallet.character_id == self.character)
                    )
                ).scalar_one(),
            )
            self.assertEqual(
                1,
                (
                    await conn.execute(
                        sa.select(sa.func.count())
                        .select_from(m.WalletTransaction)
                        .where(m.WalletTransaction.source_request_id == request.request_id)
                    )
                ).scalar_one(),
            )
            self.assertEqual(
                1,
                (
                    await conn.execute(
                        sa.select(sa.func.count())
                        .select_from(m.CharacterPost)
                        .where(m.CharacterPost.source_request_id == request.request_id)
                    )
                ).scalar_one(),
            )

    async def test_concurrent_cancel_and_approve_has_one_terminal_result(self):
        request = await self.workflow.submit_post(
            telegram_id=self.player_tg,
            character_id=self.character,
            url=f"https://example.org/{self.suffix}/race",
            post_type="solo",
            submission_key=f"race_{self.suffix}",
        )
        results = await asyncio.wait_for(
            asyncio.gather(
                self.workflow.approve_request(telegram_id=self.admin_tg, request_id=request.request_id),
                self.workflow.cancel_request(telegram_id=self.player_tg, request_id=request.request_id),
                return_exceptions=True,
            ),
            timeout=15,
        )
        successful = [result for result in results if not isinstance(result, Exception)]
        self.assertEqual(1, len(successful))
        self.assertIsInstance(next(result for result in results if isinstance(result, Exception)), ConflictError)
        self.assertIn(successful[0].status, {"approved", "cancelled"})

    async def test_concurrent_restores_return_conflict_without_creating_two_playing_characters(self):
        async with self.engine.begin() as conn:
            await conn.execute(
                sa.update(m.Character)
                .where(m.Character.character_id == self.character)
                .values(status="archived", is_active=False)
            )
            second = (
                await conn.execute(
                    sa.insert(m.Character)
                    .values(
                        user_id=self.player.user_id,
                        name=f"Архив {self.suffix}",
                        village_id=self.village,
                        rank_id=self.rank,
                        status="archived",
                        is_active=False,
                    )
                    .returning(m.Character.character_id)
                )
            ).scalar_one()
        requests = []
        for character_id in [self.character, second]:
            requests.append(
                await self.workflow.submit_status_change(
                    telegram_id=self.admin_tg,
                    character_id=character_id,
                    status="active",
                    submission_key=f"restore-{self.suffix}-{character_id}",
                )
            )
        for request in requests:
            self.assertTrue(
                (
                    await self.workflow.preview_decision(telegram_id=self.admin_tg, request_id=request.request_id)
                ).can_approve
            )
        results = await asyncio.wait_for(
            asyncio.gather(
                *[
                    self.workflow.approve_request(telegram_id=self.admin_tg, request_id=request.request_id)
                    for request in requests
                ],
                return_exceptions=True,
            ),
            timeout=15,
        )
        successful = [result for result in results if not isinstance(result, Exception)]
        self.assertEqual(1, len(successful))
        self.assertEqual("approved", successful[0].status)
        self.assertIsInstance(next(result for result in results if isinstance(result, Exception)), ConflictError)
        async with self.engine.connect() as conn:
            self.assertEqual(
                1,
                (
                    await conn.execute(
                        sa.select(sa.func.count())
                        .select_from(m.Character)
                        .where(m.Character.user_id == self.player.user_id, m.Character.status == "active")
                    )
                ).scalar_one(),
            )

    async def test_profile_transfer_removes_old_scope_and_stale_updates_fail(self):
        first = await self.workflow.submit_profile_change(
            telegram_id=self.player_tg,
            character_id=self.character,
            changes={"name": "Новое имя"},
            submission_key=f"profile_{self.suffix}",
        )
        transfer = await self.workflow.submit_profile_change(
            telegram_id=self.super_tg,
            character_id=self.character,
            changes={"village_id": None},
            submission_key=f"transfer_{self.suffix}",
        )
        await self.workflow.approve_request(telegram_id=self.super_tg, request_id=transfer.request_id)
        with self.assertRaises(AccessDeniedError):
            await self.workflow.approve_request(telegram_id=self.admin_tg, request_id=first.request_id)
        with self.assertRaises(ConflictError):
            await self.workflow.approve_request(telegram_id=self.super_tg, request_id=first.request_id)

    async def test_unknown_baseline_rejects_effects_without_changing_request(self):
        request = await self.workflow.submit_adjustment(
            telegram_id=self.admin_tg,
            character_id=self.character,
            effects=[{"kind": "wallet", "character_id": self.character, "amount_ryo": 1}],
            description="Проверка неизвестного баланса",
            submission_key=f"unknown_{self.suffix}",
        )
        with self.assertRaises(ConflictError):
            await self.workflow.approve_request(telegram_id=self.admin_tg, request_id=request.request_id)
        self.assertEqual(
            "pending",
            (await self.workflow.get_request(telegram_id=self.admin_tg, request_id=request.request_id)).status,
        )

    async def test_class_removal_targets_one_acquisition_and_preserves_history(self):
        async with self.engine.begin() as conn:
            class_id = (await conn.execute(sa.select(m.ShinobiClass.class_id).limit(1))).scalar_one()
            ids = []
            for _ in range(2):
                ids.append(
                    (
                        await conn.execute(
                            sa.insert(m.CharacterClass)
                            .values(character_id=self.character, class_id=class_id)
                            .returning(m.CharacterClass.character_class_id)
                        )
                    ).scalar_one()
                )
        request = await self.workflow.submit_adjustment(
            telegram_id=self.admin_tg,
            character_id=self.character,
            effects=[
                {
                    "kind": "class",
                    "character_id": self.character,
                    "class_id": class_id,
                    "action": "remove",
                    "character_class_id": ids[0],
                }
            ],
            description="Снятие конкретного приобретения",
            submission_key=f"class_{self.suffix}",
        )
        await self.workflow.approve_request(telegram_id=self.admin_tg, request_id=request.request_id)
        async with self.engine.connect() as conn:
            rows = (
                await conn.execute(
                    sa.select(m.CharacterClass.is_active, m.CharacterClass.revoked_request_id)
                    .where(m.CharacterClass.character_class_id.in_(ids))
                    .order_by(m.CharacterClass.character_class_id)
                )
            ).all()
        self.assertEqual([(False, request.request_id), (True, None)], rows)

    async def test_full_import_preserves_item_tree_unknown_values_and_original(self):
        async with self.engine.begin() as conn:
            await conn.execute(
                sa.update(m.Character)
                .where(m.Character.character_id == self.character)
                .values(status="archived", is_active=False)
            )
            rank = (await conn.execute(sa.select(m.Rank.code).where(m.Rank.rank_id == self.rank))).scalar_one()
        imports = DossierImportService(self.operations, MemoryDocumentStore())
        await approve_registration(
            self.operations, telegram_id=self.player_tg, reviewer_telegram_id=self.super_tg, village_id=self.village
        )
        draft = await imports.start_import(telegram_id=self.player_tg)
        draft = await imports.add_source(
            telegram_id=self.player_tg,
            draft_id=draft.draft_id,
            text=f"Имя: Новый {self.suffix}\nДеревня: Деревня {self.suffix}\nРанг: {rank}",
        )
        draft = await imports.parse_source(telegram_id=self.player_tg, draft_id=draft.draft_id)
        snapshot = {
            "profile": {"name": f"Новый {self.suffix}", "village": f"biz_{self.suffix}", "rank": rank},
            "stats": [{"code": "chakra", "base": "100"}],
            "classes": [f"Класс {self.suffix}", f"Класс {self.suffix}"],
            "techniques": [
                {
                    "kind": "combat",
                    "name": f"Техника {self.suffix}",
                    "rank": "B",
                    "technique_type": "attack",
                    "description": "Исходное описание",
                    "status": "learning",
                },
                {
                    "kind": "social",
                    "name": f"Социальная {self.suffix}",
                    "category": "tactical",
                    "description": "Описание социальной техники",
                    "status": "sealed",
                },
            ],
            "inventory": [
                {
                    "key": "bag",
                    "name": f"Сумка {self.suffix}",
                    "quantity": "1",
                    "is_container": True,
                    "capacity": "10",
                    "category": "container",
                    "location": "carried",
                    "condition": "good",
                },
                {
                    "key": "kunai",
                    "name": f"Кунай {self.suffix}",
                    "parent_key": "bag",
                    "quantity": "1",
                    "weight": "1",
                    "is_container": False,
                    "category": "weapon",
                    "condition": "good",
                    "modifications": [
                        {
                            "name": "Печать",
                            "modification_type": "seal",
                            "description": "Механика печати",
                            "author": f"Герой {self.suffix} (Нин=3)",
                            "properties": {"uses": 2},
                        },
                        {
                            "name": "Своя печать",
                            "modification_type": "seal",
                            "description": "Механика собственной печати",
                            "author": f"Новый {self.suffix} (Нин=3)",
                        },
                    ],
                },
            ],
            "wallet_ryo": 300,
            "battle_statistics": {"wins": 2, "losses": 1},
            "mission_statistics": [{"rank": "D", "successes": 3}],
        }
        draft = await imports.update_draft(
            telegram_id=self.player_tg, draft_id=draft.draft_id, snapshot=snapshot, expected_revision=draft.revision
        )
        request = await imports.submit_import(telegram_id=self.player_tg, draft_id=draft.draft_id)
        resolutions = {
            path: {"create_new": True}
            for path in [
                "classes.0",
                "classes.1",
                "techniques.0.name",
                "techniques.1.name",
                "inventory.0.name",
                "inventory.1.name",
            ]
        }
        resolutions["techniques.1.name"]["metadata"] = {"is_basic": False}
        await self.workflow.save_review_draft(
            telegram_id=self.admin_tg, request_id=request.request_id, resolutions=resolutions
        )
        approved = await self.workflow.approve_request(telegram_id=self.admin_tg, request_id=request.request_id)
        async with self.engine.connect() as conn:
            character_id = approved.result_character_id
            items = (
                await conn.execute(
                    sa.select(
                        m.InventoryItem.inventory_item_id, m.InventoryItem.parent_item_id, m.InventoryItem.quantity
                    )
                    .where(m.InventoryItem.character_id == character_id)
                    .order_by(m.InventoryItem.inventory_item_id)
                )
            ).all()
            self.assertEqual(items[0][0], items[1][1])
            self.assertEqual(1, items[1][2])
            self.assertEqual(
                2,
                (
                    await conn.execute(
                        sa.select(sa.func.count())
                        .select_from(m.ItemModification)
                        .join(
                            m.InventoryItem, m.InventoryItem.inventory_item_id == m.ItemModification.inventory_item_id
                        )
                        .where(m.InventoryItem.character_id == character_id)
                    )
                ).scalar_one(),
            )
            authors = (
                (
                    await conn.execute(
                        sa.select(m.ItemModification.author_character_id)
                        .join(
                            m.InventoryItem, m.InventoryItem.inventory_item_id == m.ItemModification.inventory_item_id
                        )
                        .where(m.InventoryItem.character_id == character_id)
                    )
                )
                .scalars()
                .all()
            )
            self.assertEqual({self.character, character_id}, set(authors))
            stat = (
                await conn.execute(
                    sa.select(
                        m.CharacterStat.base_value, m.CharacterStat.bonus_value, m.CharacterStat.temporary_value
                    ).where(m.CharacterStat.character_id == character_id)
                )
            ).one()
            self.assertEqual((100, None, None), stat)
            self.assertIsNone(
                (
                    await conn.execute(
                        sa.select(m.CharacterBattleStatistic.draws).where(
                            m.CharacterBattleStatistic.character_id == character_id
                        )
                    )
                ).scalar_one()
            )
            self.assertEqual(
                "sealed",
                (
                    await conn.execute(
                        sa.select(m.CharacterSocialTechnique.status).where(
                            m.CharacterSocialTechnique.character_id == character_id
                        )
                    )
                ).scalar_one(),
            )
            self.assertIsNone(
                (
                    await conn.execute(
                        sa.select(m.CharacterCombatTechnique.training_posts).where(
                            m.CharacterCombatTechnique.character_id == character_id
                        )
                    )
                ).scalar_one()
            )
            self.assertEqual(
                300,
                (
                    await conn.execute(
                        sa.select(m.CharacterWallet.balance_ryo).where(m.CharacterWallet.character_id == character_id)
                    )
                ).scalar_one(),
            )
            self.assertEqual(
                2,
                (
                    await conn.execute(
                        sa.select(sa.func.count())
                        .select_from(m.CharacterClass)
                        .where(m.CharacterClass.character_id == character_id)
                    )
                ).scalar_one(),
            )


if __name__ == "__main__":
    unittest.main()
