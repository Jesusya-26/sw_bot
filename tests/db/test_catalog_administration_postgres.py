"""Validate catalog commits against real concurrent transactions and owned inventory."""

import asyncio
import json
import os
import unittest
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.modules.catalogs.admin_service import CatalogAdministrationService
from sw_bot.modules.workflow.service import WorkflowService
from tests.business.postgres_business import EngineManager


@unittest.skipUnless(os.environ.get("SW_TEST_POSTGRES_DSN"), "requires a disposable PostgreSQL database")
class CatalogAdministrationPostgresTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        dsn = os.environ["SW_TEST_POSTGRES_DSN"].replace("postgresql://", "postgresql+asyncpg://", 1)
        self.engine = create_async_engine(dsn, pool_size=5)
        self.addAsyncCleanup(self.engine.dispose)
        self.token = uuid4().hex[:12]
        self.telegram_id = int(uuid4().hex[:12], 16)
        async with self.engine.begin() as connection:
            self.user_id = (
                await connection.execute(
                    sa.insert(db.TelegramUser)
                    .values(telegram_id=self.telegram_id, is_superadmin=True)
                    .returning(db.TelegramUser.user_id)
                )
            ).scalar_one()
        self.service = CatalogAdministrationService(OperationFactory(EngineManager(self.engine)))

    async def item(self, name, **fields):
        return await self.service.save_entry(
            telegram_id=self.telegram_id, kind="item", values={"fields": {"name": f"{name}_{self.token}", **fields}}
        )

    async def test_parallel_import_previews_keep_both_drafts(self):
        batches = await asyncio.gather(
            self.service.preview_batch(telegram_id=self.telegram_id, kind="item", source_text='[{"name":"Альфа"}]'),
            self.service.preview_batch(telegram_id=self.telegram_id, kind="item", source_text='[{"name":"Бета"}]'),
        )
        self.assertNotEqual(batches[0]["batch_id"], batches[1]["batch_id"])
        current = await self.service.latest_batches(telegram_id=self.telegram_id)
        self.assertCountEqual([batch["batch_id"] for batch in batches], [batch["batch_id"] for batch in current])
        self.assertEqual(["Альфа", "Бета"], [batch["entries"][0]["name"] for batch in batches])

    async def test_concurrent_edits_have_one_winner_and_no_lost_update(self):
        entry = await self.item("concurrent", weight="1")
        results = await asyncio.wait_for(
            asyncio.gather(
                *[
                    self.service.save_entry(
                        telegram_id=self.telegram_id,
                        kind="item",
                        entry_id=entry["entry_id"],
                        expected_revision=entry["revision"],
                        values={"fields": {"weight": str(value)}},
                    )
                    for value in (2, 3)
                ],
                return_exceptions=True,
            ),
            timeout=20,
        )
        self.assertEqual(1, sum(isinstance(result, ConflictError) for result in results))
        self.assertEqual(1, sum(isinstance(result, dict) for result in results))
        async with self.engine.connect() as connection:
            count = (
                await connection.execute(
                    sa.select(sa.func.count())
                    .select_from(db.CatalogChange)
                    .where(db.CatalogChange.kind == "item", db.CatalogChange.entry_id == entry["entry_id"])
                )
            ).scalar_one()
            self.assertEqual(2, count)

    async def test_invalid_shared_capacity_rolls_back_the_entire_batch(self):
        container = await self.service.save_entry(
            telegram_id=self.telegram_id,
            kind="item",
            values={
                "fields": {"name": f"container_{self.token}", "is_container": True, "capacity": "10", "weight": "1"},
                "container_profile": {"storage_kind": "physical"},
            },
        )
        cargo = await self.item("cargo", weight="2")
        async with self.engine.begin() as connection:
            character = (
                await connection.execute(
                    sa.insert(db.Character)
                    .values(user_id=self.user_id, name=f"character_{self.token}", status="active", is_active=True)
                    .returning(db.Character.character_id)
                )
            ).scalar_one()
            parent = (
                await connection.execute(
                    sa.insert(db.InventoryItem)
                    .values(character_id=character, item_template_id=container["entry_id"], location="carried")
                    .returning(db.InventoryItem.inventory_item_id)
                )
            ).scalar_one()
            await connection.execute(
                sa.insert(db.InventoryItem).values(
                    character_id=character, item_template_id=cargo["entry_id"], parent_item_id=parent, quantity="4"
                )
            )
        source = [
            {"name": f"rollback_{self.token}"},
            {
                "entry_id": container["entry_id"],
                "expected_revision": container["revision"],
                "fields": {"capacity": "6"},
            },
        ]
        batch = await self.service.preview_batch(
            telegram_id=self.telegram_id, kind="item", source_text=json.dumps(source)
        )
        self.assertTrue(batch["can_apply"], batch)
        with self.assertRaises(ApplicationValidationError):
            await self.service.apply_batch(
                telegram_id=self.telegram_id, batch_id=batch["batch_id"], expected_version=batch["version"]
            )
        search = await self.service.search_entries(
            telegram_id=self.telegram_id, kind="item", query=f"rollback_{self.token}"
        )
        self.assertEqual([], search["entries"])
        current = await self.service.get_entry(
            telegram_id=self.telegram_id, kind="item", entry_id=container["entry_id"]
        )
        self.assertEqual("10", current["values"]["fields"]["capacity"])
        self.assertFalse(
            (await self.service.get_batch(telegram_id=self.telegram_id, batch_id=batch["batch_id"]))["is_applied"]
        )

    async def test_catalog_change_evidence_is_immutable_in_postgresql(self):
        entry = await self.item("immutable")
        async with self.engine.begin() as connection:
            for statement in (
                sa.update(db.CatalogChange).where(db.CatalogChange.entry_id == entry["entry_id"]).values(after={}),
                sa.delete(db.CatalogChange).where(db.CatalogChange.entry_id == entry["entry_id"]),
            ):
                with self.assertRaises(DBAPIError):
                    async with connection.begin_nested():
                        await connection.execute(statement)

    async def test_force_delete_keeps_approved_technique_reference(self):
        technique = await self.service.save_entry(
            telegram_id=self.telegram_id, kind="combat", values={"fields": {"name": f"Личная_{self.token}"}}
        )
        entry_id = technique["entry_id"]
        async with self.engine.begin() as connection:
            owner_id = await connection.scalar(
                sa.insert(db.TelegramUser).values(telegram_id=self.telegram_id + 1).returning(db.TelegramUser.user_id)
            )
            character_id = await connection.scalar(
                sa.insert(db.Character)
                .values(user_id=owner_id, name=f"character_{self.token}", status="active", is_active=True)
                .returning(db.Character.character_id)
            )
        workflow = WorkflowService(OperationFactory(EngineManager(self.engine)))
        grant = {
            "telegram_id": self.telegram_id,
            "character_id": character_id,
            "description": "Освоение",
            "effects": [
                {
                    "kind": "technique",
                    "action": "grant",
                    "technique_kind": "combat",
                    "character_id": character_id,
                    "combat_technique_id": entry_id,
                }
            ],
        }
        proposal = await workflow.submit_adjustment(**grant)
        pending = await workflow.submit_adjustment(**grant)
        request_id = proposal.request_id
        await workflow.approve_request(telegram_id=self.telegram_id, request_id=request_id)
        target = {"telegram_id": self.telegram_id, "kind": "combat", "entry_id": entry_id}
        impact = await self.service.deletion_dependencies(**target)
        self.assertEqual({"dossier": 1, "history": 1, "blocked": 0}, impact["counts"])
        await self.service.delete_entry(
            **target, expected_revision=technique["revision"], impact_revision=impact["revision"]
        )
        with self.assertRaises(ApplicationValidationError):
            await self.service.get_entry(**target)
        review = await workflow.get_review_card(telegram_id=self.telegram_id, request_id=pending.request_id)
        self.assertFalse(review.can_approve)
        self.assertTrue(review.issues)
        async with self.engine.connect() as connection:
            self.assertIsNone(
                await connection.scalar(
                    sa.select(db.CharacterCombatTechnique.character_id).where(
                        db.CharacterCombatTechnique.combat_technique_id == entry_id
                    )
                )
            )
            self.assertEqual(
                entry_id,
                await connection.scalar(
                    sa.select(db.RequestTechniqueEffect.combat_technique_id).where(
                        db.RequestTechniqueEffect.request_id == request_id
                    )
                ),
            )

    async def test_migrated_column_contract_matches_all_new_catalog_models(self):
        async with self.engine.connect() as connection:

            def inspect_contract(sync):
                inspector = sa.inspect(sync)
                for model in (db.CatalogChange, db.LineageCatalogOrigin, db.Clan, db.Element, db.CombatTechnique):
                    table = model.__table__
                    actual = {
                        column["name"]: column for column in inspector.get_columns(table.name, schema=table.schema)
                    }
                    self.assertEqual(set(table.columns.keys()), set(actual), table.fullname)
                    for column in table.columns:
                        self.assertEqual(
                            column.nullable, actual[column.name]["nullable"], f"{table.fullname}.{column.name}"
                        )

            await connection.run_sync(inspect_contract)
