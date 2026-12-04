"""PostgreSQL serializes the last mission place and rolls back partial rewards."""

import asyncio
import os
import unittest
from contextlib import asynccontextmanager
from unittest.mock import patch
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import create_async_engine

from sw_bot.application.errors import ConflictError
from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.modules.economy.effect_handlers.wallet import WalletHandler
from sw_bot.modules.missions.service import MissionService
from sw_bot.modules.workflow.service import WorkflowService


class Manager:
    def __init__(self, engine):
        self.engine = engine

    @asynccontextmanager
    async def transaction(self):
        async with self.engine.begin() as connection:
            yield connection


@unittest.skipUnless(os.environ.get("SW_TEST_POSTGRES_DSN"), "requires a disposable PostgreSQL database")
class MissionPostgresTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        dsn = os.environ["SW_TEST_POSTGRES_DSN"].replace("postgresql://", "postgresql+asyncpg://", 1)
        self.engine = create_async_engine(dsn, pool_size=4)
        self.addAsyncCleanup(self.engine.dispose)
        operations = OperationFactory(Manager(self.engine))
        self.missions = MissionService(operations)
        self.workflow = WorkflowService(operations)
        suffix = uuid4().hex[:12]
        self.telegram_ids = [int(suffix, 16) + index for index in range(4)]
        self.characters = []
        async with self.engine.begin() as connection:
            village = (
                await connection.execute(
                    sa.insert(db.Village)
                    .values(code="mission_" + suffix, name="Деревня миссий")
                    .returning(db.Village.village_id)
                )
            ).scalar_one()
            rank = (await connection.execute(sa.select(db.Rank.rank_id).limit(1))).scalar_one()
            for index, telegram_id in enumerate(self.telegram_ids):
                user_id = (
                    await connection.execute(
                        sa.insert(db.TelegramUser)
                        .values(telegram_id=telegram_id, is_superadmin=index >= 2)
                        .returning(db.TelegramUser.user_id)
                    )
                ).scalar_one()
                if index < 2:
                    character_id = (
                        await connection.execute(
                            sa.insert(db.Character)
                            .values(
                                user_id=user_id,
                                village_id=village,
                                rank_id=rank,
                                name=f"Участник {index}",
                                status="active",
                                is_active=True,
                            )
                            .returning(db.Character.character_id)
                        )
                    ).scalar_one()
                    self.characters.append(character_id)
                    await connection.execute(
                        sa.insert(db.CharacterWallet).values(character_id=character_id, balance_ryo=0)
                    )
                    await connection.execute(
                        sa.insert(db.CharacterMissionStatistic).values(
                            character_id=character_id, mission_rank="D", success_count=0, failure_count=0
                        )
                    )
        self.village = village

    async def create(self, limit):
        return await self.missions.create_mission(
            telegram_id=self.telegram_ids[2],
            village_id=self.village,
            title="Проверка",
            description="Миссия",
            mission_rank="D",
            max_participants=limit,
        )

    async def count_members(self, mission_id):
        async with self.engine.connect() as connection:
            return (
                await connection.execute(
                    sa.select(sa.func.count())
                    .select_from(db.MissionParticipant)
                    .where(db.MissionParticipant.mission_id == mission_id)
                )
            ).scalar_one()

    async def test_competing_direct_assignments_cannot_exceed_capacity(self):
        mission = await self.create(1)

        async def assign(index):
            try:
                await self.missions.assign_participant(
                    telegram_id=self.telegram_ids[2 + index],
                    mission_id=mission.mission_id,
                    character_id=self.characters[index],
                )
                return "assigned"
            except ConflictError:
                return "full"

        outcomes = await asyncio.wait_for(asyncio.gather(assign(0), assign(1)), timeout=20)
        self.assertCountEqual(outcomes, ["assigned", "full"])
        self.assertEqual(await self.count_members(mission.mission_id), 1)

    async def test_replacement_serializes_with_launch_at_capacity(self):
        mission = await self.create(1)
        await self.missions.assign_participant(
            telegram_id=self.telegram_ids[2], mission_id=mission.mission_id, character_id=self.characters[0]
        )

        async def replace():
            try:
                await self.missions.replace_participant(
                    telegram_id=self.telegram_ids[2],
                    mission_id=mission.mission_id,
                    character_id=self.characters[0],
                    replacement_character_id=self.characters[1],
                )
                return True
            except ConflictError:
                return False

        replaced, _ = await asyncio.wait_for(
            asyncio.gather(
                replace(), self.missions.start_mission(telegram_id=self.telegram_ids[3], mission_id=mission.mission_id)
            ),
            timeout=20,
        )
        current = await self.missions.get_mission(telegram_id=self.telegram_ids[2], mission_id=mission.mission_id)
        self.assertEqual(current.data["status"], "in_progress")
        self.assertEqual(
            [row["character_id"] for row in current.participants],
            [self.characters[1] if replaced else self.characters[0]],
        )

    async def test_competing_join_approvals_leave_one_pending_without_overbooking(self):
        mission = await self.create(1)
        await self.missions.publish_mission(
            telegram_id=self.telegram_ids[2], mission_id=mission.mission_id, audience="village"
        )
        requests = [
            await self.missions.request_participation(
                telegram_id=self.telegram_ids[index], mission_id=mission.mission_id, character_id=self.characters[index]
            )
            for index in range(2)
        ]

        async def approve(index):
            try:
                await self.workflow.approve_request(
                    telegram_id=self.telegram_ids[2 + index], request_id=requests[index].request_id
                )
                return "approved"
            except ConflictError:
                return "full"

        outcomes = await asyncio.wait_for(asyncio.gather(approve(0), approve(1)), timeout=20)
        self.assertCountEqual(outcomes, ["approved", "full"])
        self.assertEqual(await self.count_members(mission.mission_id), 1)
        async with self.engine.connect() as connection:
            statuses = (
                (
                    await connection.execute(
                        sa.select(db.Request.status).where(
                            db.Request.request_id.in_([request.request_id for request in requests])
                        )
                    )
                )
                .scalars()
                .all()
            )
            self.assertCountEqual(statuses, ["pending", "approved"])

    async def prepare_completion(self):
        mission = await self.create(2)
        for character_id in self.characters:
            await self.missions.assign_participant(
                telegram_id=self.telegram_ids[2], mission_id=mission.mission_id, character_id=character_id
            )
        await self.missions.start_mission(telegram_id=self.telegram_ids[2], mission_id=mission.mission_id)
        request = await self.missions.submit_completion(
            telegram_id=self.telegram_ids[0],
            mission_id=mission.mission_id,
            character_id=self.characters[0],
            result="success",
            report="Готово",
        )
        preview = await self.workflow.get_review_card(telegram_id=self.telegram_ids[2], request_id=request.request_id)
        for participant, amount in zip(preview.snapshot["participants"], (7, 11)):
            participant.update(result="success", reward_ryo=amount)
        await self.workflow.save_review_draft(
            telegram_id=self.telegram_ids[2],
            request_id=request.request_id,
            snapshot=preview.snapshot,
            expected_version=preview.version,
        )
        return mission, request

    async def test_completion_pays_and_counts_once(self):
        mission, request = await self.prepare_completion()
        for _ in range(2):
            await self.workflow.approve_request(telegram_id=self.telegram_ids[2], request_id=request.request_id)
        async with self.engine.connect() as connection:
            balances = (
                (
                    await connection.execute(
                        sa.select(db.CharacterWallet.balance_ryo)
                        .where(db.CharacterWallet.character_id.in_(self.characters))
                        .order_by(db.CharacterWallet.character_id)
                    )
                )
                .scalars()
                .all()
            )
            self.assertEqual(balances, [7, 11])
            self.assertEqual(
                (
                    await connection.execute(
                        sa.select(sa.func.count())
                        .select_from(db.WalletTransaction)
                        .where(db.WalletTransaction.source_request_id == request.request_id)
                    )
                ).scalar_one(),
                2,
            )
            counts = (
                (
                    await connection.execute(
                        sa.select(db.CharacterMissionStatistic.success_count).where(
                            db.CharacterMissionStatistic.character_id.in_(self.characters),
                            db.CharacterMissionStatistic.mission_rank == "D",
                        )
                    )
                )
                .scalars()
                .all()
            )
            self.assertEqual(counts, [1, 1])
        self.assertEqual(
            (await self.missions.get_mission(telegram_id=self.telegram_ids[0], mission_id=mission.mission_id)).data[
                "total_reward_ryo"
            ],
            18,
        )

    async def test_error_in_second_reward_rolls_back_the_entire_completion(self):
        mission, request = await self.prepare_completion()
        original = WalletHandler.apply
        calls = 0

        async def fail_second(handler, context, request_id, change, effect_id):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError("second reward failed")
            await original(handler, context, request_id, change, effect_id)

        with patch.object(WalletHandler, "apply", fail_second):
            with self.assertRaisesRegex(RuntimeError, "second reward failed"):
                await self.workflow.approve_request(telegram_id=self.telegram_ids[2], request_id=request.request_id)
        async with self.engine.connect() as connection:
            balances = (
                (
                    await connection.execute(
                        sa.select(db.CharacterWallet.balance_ryo).where(
                            db.CharacterWallet.character_id.in_(self.characters)
                        )
                    )
                )
                .scalars()
                .all()
            )
            self.assertEqual(balances, [0, 0])
            self.assertEqual(
                (
                    await connection.execute(
                        sa.select(sa.func.count())
                        .select_from(db.WalletTransaction)
                        .where(db.WalletTransaction.source_request_id == request.request_id)
                    )
                ).scalar_one(),
                0,
            )
            self.assertEqual(
                (
                    await connection.execute(
                        sa.select(db.Request.status).where(db.Request.request_id == request.request_id)
                    )
                ).scalar_one(),
                "pending",
            )
        self.assertEqual(
            (await self.missions.get_mission(telegram_id=self.telegram_ids[0], mission_id=mission.mission_id)).data[
                "status"
            ],
            "in_progress",
        )
