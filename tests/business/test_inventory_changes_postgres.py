"""Inventory proposals and competing approvals on a dedicated migrated PostgreSQL."""

import asyncio
import os
import secrets
import unittest
from contextlib import asynccontextmanager
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import create_async_engine

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.modules.inventory.service import InventoryChangeService
from sw_bot.modules.workflow.dossier_changes import DossierChangeService
from sw_bot.modules.workflow.service import WorkflowService
from sw_bot.modules.workflow.storage import add

DSN = os.environ.get("SW_INVENTORY_CHANGE_TEST_URL")


@unittest.skipUnless(DSN, "requires SW_INVENTORY_CHANGE_TEST_URL pointing to a dedicated migrated test database")
class InventoryChangePostgresTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine(DSN.replace("postgresql://", "postgresql+asyncpg://"))
        self.addAsyncCleanup(self.engine.dispose)

        class Manager:
            @asynccontextmanager
            async def transaction(inner):
                async with self.engine.begin() as connection:
                    yield connection

        operations = OperationFactory(Manager())
        self.inventory = InventoryChangeService(operations)
        self.changes = DossierChangeService(operations)
        self.workflow = WorkflowService(operations)
        self.owner_telegram, self.reviewer_telegram = secrets.randbits(45), secrets.randbits(45)
        async with self.engine.begin() as connection:
            self.owner = await add(connection, db.TelegramUser, telegram_id=self.owner_telegram)
            await add(connection, db.TelegramUser, telegram_id=self.reviewer_telegram, is_superadmin=True)
            self.character = await add(
                connection, db.Character, user_id=self.owner, name="Inventory change test", status="active"
            )
            self.template = await add(
                connection,
                db.ItemTemplate,
                code=secrets.token_hex(12),
                name="Canonical kunai",
                weight=1,
                is_stackable=True,
            )

    def effect(self, action, **values):
        return dict(kind="inventory", character_id=self.character, action=action, **values)

    async def state(self, **values):
        return await self.inventory.get_inventory(
            telegram_id=self.owner_telegram, character_id=self.character, **values
        )

    async def submit(self, effects):
        return await self.changes.submit_change(
            telegram_id=self.owner_telegram,
            character_id=self.character,
            effects=effects,
            reason="PostgreSQL inventory test",
        )

    async def approve(self, request):
        return await self.workflow.approve_request(telegram_id=self.reviewer_telegram, request_id=request.request_id)

    async def new_item(self, quantity="4"):
        request = await self.submit([self.effect("add", item_template_id=self.template, quantity=quantity)])
        await self.approve(request)
        return (await self.state())["items"][0]

    async def test_reviewed_modifications_and_statistics_pass_postgres_request_guards(self):
        item = await self.new_item(quantity="1")
        request = await self.submit(
            [
                self.effect(
                    "update",
                    inventory_item_id=item["inventory_item_id"],
                    expected_state=(await self.state())["state_token"],
                    changes={
                        "modifications": [{"kind": "craft", "name": "Обмотка", "description": "Укреплена рукоять"}]
                    },
                )
            ]
        )
        await self.approve(request)
        modifications = (await self.state())["items"][0]["modifications"]
        self.assertEqual(
            [(mod["name"], mod["description"]) for mod in modifications], [("Обмотка", "Укреплена рукоять")]
        )
        statistics = await self.submit(
            [
                {
                    "kind": "statistics",
                    "character_id": self.character,
                    "mission_rank": None,
                    "counter": "wins",
                    "count": 3,
                    "expected_count": None,
                }
            ]
        )
        self.assertEqual((await self.approve(statistics)).status, "approved")
        async with self.engine.connect() as connection:
            self.assertEqual(
                3,
                await connection.scalar(
                    sa.select(db.CharacterBattleStatistic.wins).where(
                        db.CharacterBattleStatistic.character_id == self.character
                    )
                ),
            )

    async def test_add_repeat_approval_partial_full_remove_and_audit_receipts(self):
        request = await self.submit([self.effect("add", item_template_id=self.template, quantity="4.5")])
        await self.approve(request)
        await self.approve(request)
        state = await self.state()
        self.assertEqual(1, len(state["items"]))
        item = state["items"][0]
        request = await self.submit(
            [
                self.effect(
                    "remove",
                    inventory_item_id=item["inventory_item_id"],
                    quantity="1.25",
                    expected_state=state["state_token"],
                )
            ]
        )
        await self.approve(request)
        state = await self.state()
        self.assertEqual(Decimal("3.25"), state["items"][0]["quantity"])
        request = await self.submit(
            [self.effect("remove", inventory_item_id=item["inventory_item_id"], expected_state=state["state_token"])]
        )
        await self.approve(request)
        self.assertEqual([], (await self.state())["items"])
        self.assertEqual(Decimal("3.25"), (await self.state(include_retired=True))["items"][0]["quantity"])

    async def test_competing_edit_approvals_apply_only_one_initial_state(self):
        item = await self.new_item()
        state = await self.state()
        requests = [
            await self.submit(
                [
                    self.effect(
                        "update",
                        inventory_item_id=item["inventory_item_id"],
                        changes={"quantity": quantity},
                        expected_state=state["state_token"],
                    )
                ]
            )
            for quantity in ("3", "2")
        ]
        results = await asyncio.gather(*(self.approve(request) for request in requests), return_exceptions=True)
        self.assertEqual(1, sum(isinstance(result, ConflictError) for result in results), results)
        self.assertEqual(1, sum(getattr(result, "status", None) == "approved" for result in results), results)
        async with self.engine.connect() as connection:
            count = (
                await connection.execute(
                    sa.select(sa.func.count())
                    .select_from(db.RequestInventoryEffect)
                    .where(
                        db.RequestInventoryEffect.character_id == self.character,
                        db.RequestInventoryEffect.action == "update",
                    )
                )
            ).scalar_one()
        self.assertEqual(1, count)

    async def test_operation_correction_keeps_one_unconsumed_prepared_technique(self):
        async with self.engine.begin() as connection:
            payload = await add(connection, db.CombatTechnique, name="Prepared payload", rank="C")
            operation = await add(connection, db.CombatTechnique, name="Sealing operation", rank="B")
            template = await add(
                connection,
                db.ItemTemplate,
                code=secrets.token_hex(12),
                name="Scroll",
                weight=0,
                is_container=True,
                capacity=10,
            )
            await add(
                connection,
                db.ContainerProfile,
                item_template_id=template,
                storage_kind="sealing",
                paper_grade="medium",
                allows_techniques=True,
                max_technique_rank="B",
            )
            item_id = await add(
                connection,
                db.InventoryItem,
                character_id=self.character,
                item_template_id=template,
                quantity=1,
                location="carried",
            )
            filling_id = await add(
                connection,
                db.SealedTechnique,
                container_item_id=item_id,
                technique_id=payload,
                sealing_technique_id=payload,
                sealed_by_character_id=self.character,
            )
        state = await self.state()
        request = await self.submit(
            [
                self.effect(
                    "update",
                    inventory_item_id=item_id,
                    changes={"sealing_technique_id": operation},
                    expected_state=state["state_token"],
                )
            ]
        )
        await self.approve(request)
        await self.approve(request)
        async with self.engine.connect() as connection:
            filling = (
                (
                    await connection.execute(
                        sa.select(db.SealedTechnique).where(
                            db.SealedTechnique.container_item_id == item_id, db.SealedTechnique.consumed_at.is_(None)
                        )
                    )
                )
                .mappings()
                .one()
            )
            original = (
                (
                    await connection.execute(
                        sa.select(db.SealedTechnique).where(db.SealedTechnique.sealed_technique_id == filling_id)
                    )
                )
                .mappings()
                .one()
            )
            ledger = (
                (
                    await connection.execute(
                        sa.select(db.RequestInventoryEffect).where(
                            db.RequestInventoryEffect.request_id == request.request_id
                        )
                    )
                )
                .mappings()
                .one()
            )
        self.assertNotEqual(filling_id, filling["sealed_technique_id"])
        self.assertIsNotNone(original["consumed_at"])
        self.assertEqual(payload, original["sealing_technique_id"])
        self.assertEqual(
            filling["sealed_technique_id"], ledger["after_state"]["sealed_technique"]["sealed_technique_id"]
        )
        self.assertEqual(payload, filling["technique_id"])
        self.assertEqual(operation, filling["sealing_technique_id"])
        self.assertIsNone(filling["consumed_at"])
        self.assertEqual(payload, ledger["before_state"]["sealed_technique"]["sealing_technique_id"])
        self.assertEqual(operation, ledger["after_state"]["sealed_technique"]["sealing_technique_id"])

        # A separate reviewed correction to the already accepted operation is
        # harmless; the immutable filling never needs a second history update.
        current = await self.state()
        repeated = await self.submit(
            [
                self.effect(
                    "update",
                    inventory_item_id=item_id,
                    changes={"sealing_technique_id": operation},
                    expected_state=current["state_token"],
                )
            ]
        )
        await self.approve(repeated)

    async def test_mixed_batch_rolls_back_when_catalog_reference_becomes_unavailable(self):
        async with self.engine.begin() as connection:
            await add(connection, db.CharacterWallet, character_id=self.character, balance_ryo=0)
        effects = [
            dict(kind="wallet", character_id=self.character, amount_ryo=10),
            self.effect("add", item_template_id=self.template, quantity="2"),
        ]
        request = await self.submit(effects)
        async with self.engine.begin() as connection:
            await connection.execute(
                sa.update(db.ItemTemplate)
                .where(db.ItemTemplate.item_template_id == self.template)
                .values(is_active=False)
            )
        with self.assertRaises(ConflictError):
            await self.approve(request)
        async with self.engine.connect() as connection:
            balance = (
                await connection.execute(
                    sa.select(db.CharacterWallet.balance_ryo).where(db.CharacterWallet.character_id == self.character)
                )
            ).scalar_one()
            count = (
                await connection.execute(
                    sa.select(sa.func.count())
                    .select_from(db.RequestInventoryEffect)
                    .where(db.RequestInventoryEffect.request_id == request.request_id)
                )
            ).scalar_one()
        self.assertEqual(0, balance)
        self.assertEqual(0, count)
        self.assertEqual([], (await self.state())["items"])

    async def test_cancellation_and_overfull_final_graph_are_atomic(self):
        request = await self.submit([self.effect("add", item_template_id=self.template, quantity="1")])
        await self.workflow.cancel_request(telegram_id=self.owner_telegram, request_id=request.request_id)
        with self.assertRaises(ConflictError):
            await self.approve(request)
        async with self.engine.begin() as connection:
            template = await add(
                connection,
                db.ItemTemplate,
                code=secrets.token_hex(12),
                name="Bag",
                weight=0,
                is_container=True,
                capacity=1,
            )
            item_id = await add(
                connection,
                db.InventoryItem,
                character_id=self.character,
                item_template_id=template,
                quantity=1,
                location="carried",
            )
        with self.assertRaises(ApplicationValidationError):
            await self.submit(
                [
                    self.effect(
                        "add",
                        item_template_id=self.template,
                        quantity="2",
                        changes={"parent_item_id": item_id, "location": None},
                    )
                ]
            )
        self.assertEqual(1, len((await self.state())["items"]))


if __name__ == "__main__":
    unittest.main()
