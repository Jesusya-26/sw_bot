"""Confirm a new intrinsic container through the normal moderation workflow."""

import unittest
from decimal import Decimal

import sqlalchemy as sa

from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as m
from sw_bot.modules.dossiers.service import DossierImportService
from sw_bot.modules.inventory.dossier_puppets import DossierPuppets
from sw_bot.modules.workflow.service import WorkflowService
from tests.business.documents import MemoryDocumentStore
from tests.business.registration import seed_approved_registration
from tests.business.storage import SqlManager


class NewContainerImportTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        operations = OperationFactory(self.manager)
        self.dossiers = DossierImportService(operations, MemoryDocumentStore())
        self.workflow = WorkflowService(operations)
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(m.TelegramUser),
                [
                    {"user_id": 1, "telegram_id": 101, "is_superadmin": False},
                    {"user_id": 2, "telegram_id": 102, "is_superadmin": True},
                ],
            )
            connection.execute(sa.insert(m.Village).values(village_id=7, code="konoha", name="Коноха"))
            connection.execute(sa.insert(m.Rank).values(rank_id=1, code="genin", name="Генин", sort_order=1))
            seed_approved_registration(connection, owner_user_id=1, village_id=7, reviewer_user_id=2)
            connection.execute(
                sa.insert(m.ItemTemplate).values(
                    item_template_id=1,
                    code="bandage",
                    name="Бинт",
                    category="medicine",
                    weight=1,
                    pack_size=1,
                    is_stackable=True,
                    is_container=False,
                )
            )

    async def test_import_materializes_named_puppets_outside_the_item_catalog(self):
        with self.manager.engine.begin() as conn:
            conn.execute(
                sa.insert(m.PuppetComponentProfile).values(item_template_id=1, component_kind="other", slot_cost=3)
            )
        draft = await self.dossiers.start_import(telegram_id=101)
        await self.dossiers.add_source(
            telegram_id=101,
            draft_id=draft.draft_id,
            text="Имя: Игрок\nДеревня: Коноха\nРанг: Генин\nСнаряжение\n"
            "Марионетка «Ястреб»:\n• Бинт ×2\nМарионется «Запасная»:\n• Бинт\nМарионетка «Пустая»:\n"
            "С собой:\n• Бинт ×1",
        )
        await self.dossiers.parse_source(telegram_id=101, draft_id=draft.draft_id)
        request = await self.dossiers.submit_import(telegram_id=101, draft_id=draft.draft_id)
        preview = await self.workflow.preview_decision(telegram_id=102, request_id=request.request_id)
        self.assertTrue(preview.can_approve, preview.issues)
        await self.workflow.approve_request(telegram_id=102, request_id=request.request_id)
        state = await DossierPuppets(OperationFactory(self.manager)).list(101)
        self.assertEqual(
            [("Ястреб", 6), ("Запасная", 3), ("Пустая", 0)], [(p["name"], p["slots"]) for p in state["puppets"]]
        )
        self.assertEqual([3], [module["slots"] for module in state["available"]])
        with self.manager.engine.connect() as conn:
            self.assertEqual(["Бинт"], list(conn.scalars(sa.select(m.ItemTemplate.name))))

    async def test_plain_inventory_item_cannot_be_approved_as_a_puppet_module(self):
        draft = await self.dossiers.start_import(telegram_id=101)
        await self.dossiers.add_source(
            telegram_id=101,
            draft_id=draft.draft_id,
            text="Имя: Игрок\nДеревня: Коноха\nРанг: Генин\nМарионетка «Ястреб»:\n• Бинт ×1",
        )
        await self.dossiers.parse_source(telegram_id=101, draft_id=draft.draft_id)
        request = await self.dossiers.submit_import(telegram_id=101, draft_id=draft.draft_id)
        preview = await self.workflow.preview_decision(telegram_id=102, request_id=request.request_id)
        self.assertFalse(preview.can_approve)
        self.assertTrue(any("стоимостью в слотах" in issue for issue in preview.issues))
        with self.manager.engine.connect() as conn:
            self.assertEqual(0, conn.scalar(sa.select(sa.func.count()).select_from(m.DossierPuppet)))

    async def test_confirmation_preserves_explicit_physical_capacity_and_stored_child(self):
        draft = await self.dossiers.start_import(telegram_id=101)
        await self.dossiers.add_source(telegram_id=101, draft_id=draft.draft_id, text="Имя: Игрок")
        await self.dossiers.update_draft(
            telegram_id=101,
            draft_id=draft.draft_id,
            snapshot={
                "schema_version": 2,
                "profile": {"name": "Игрок", "village": "konoha", "rank": "genin"},
                "inventory": [
                    {
                        "key": "bag",
                        "name": "Новая сумка",
                        "quantity": "1",
                        "location": "carried",
                        "condition": "good",
                        "category": "container",
                        "weight": "0",
                        "pack_size": "1",
                        "is_stackable": False,
                        "is_container": True,
                        "capacity": "30",
                    },
                    {
                        "key": "cargo",
                        "name": "Бинт",
                        "quantity": "2",
                        "parent_key": "bag",
                        "placement_kind": "stored",
                        "condition": "good",
                    },
                ],
            },
        )
        request = await self.dossiers.submit_import(telegram_id=101, draft_id=draft.draft_id)
        await self.workflow.save_review_draft(
            telegram_id=102,
            request_id=request.request_id,
            resolutions={
                "inventory.0.name": {
                    "create_new": True,
                    "metadata": {
                        "catalog_kind": "special_order",
                        "name": "Новая сумка",
                        "description": "Сумка для хранения снаряжения.",
                        "category": "container",
                        "weight": "0",
                        "is_wearable": False,
                        "is_container": True,
                        "capacity": "30",
                        "container_profile": {"storage_kind": "physical", "capacity_unit": "weight"},
                    },
                },
            },
        )
        preview = await self.workflow.preview_decision(telegram_id=102, request_id=request.request_id)
        self.assertTrue(preview.can_approve, preview.issues)
        await self.workflow.approve_request(telegram_id=102, request_id=request.request_id)
        with self.manager.engine.connect() as connection:
            template = (
                connection.execute(sa.select(m.ItemTemplate).where(m.ItemTemplate.name == "Новая сумка"))
                .mappings()
                .one()
            )
            self.assertTrue(template["is_container"])
            self.assertEqual(template["capacity"], Decimal("30"))
            profile = connection.execute(sa.select(m.ContainerProfile)).mappings().one()
            self.assertEqual(profile["item_template_id"], template["item_template_id"])
            self.assertEqual(profile["storage_kind"], "physical")
            items = (
                connection.execute(sa.select(m.InventoryItem).order_by(m.InventoryItem.inventory_item_id))
                .mappings()
                .all()
            )
            self.assertEqual(items[1]["parent_item_id"], items[0]["inventory_item_id"])
            self.assertEqual(items[1]["placement_kind"], "stored")

    async def test_existing_capacity_conflict_requires_explicit_match_without_overwriting_catalog(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(m.ItemTemplate).values(
                    item_template_id=2,
                    code="bag",
                    name="Сумка",
                    category="container",
                    weight=0,
                    pack_size=1,
                    is_stackable=False,
                    is_container=True,
                    capacity=50,
                )
            )
        draft = await self.dossiers.start_import(telegram_id=101)
        await self.dossiers.add_source(telegram_id=101, draft_id=draft.draft_id, text="Имя: Игрок")
        await self.dossiers.update_draft(
            telegram_id=101,
            draft_id=draft.draft_id,
            snapshot={
                "schema_version": 2,
                "profile": {"name": "Игрок", "village": "konoha", "rank": "genin"},
                "inventory": [
                    {
                        "key": "bag",
                        "name": "Сумка",
                        "quantity": "1",
                        "location": "carried",
                        "is_container": True,
                        "capacity": "30",
                    }
                ],
            },
        )
        request = await self.dossiers.submit_import(telegram_id=101, draft_id=draft.draft_id)
        preview = await self.workflow.preview_decision(telegram_id=102, request_id=request.request_id)
        self.assertFalse(preview.can_approve)
        self.assertTrue(any("capacity" in issue for issue in preview.issues))
        await self.workflow.save_review_draft(
            telegram_id=102,
            request_id=request.request_id,
            resolutions={
                "inventory.0.name": {"existing_id": 2},
            },
        )
        preview = await self.workflow.preview_decision(telegram_id=102, request_id=request.request_id)
        self.assertTrue(preview.can_approve, preview.issues)
        await self.workflow.approve_request(telegram_id=102, request_id=request.request_id)
        with self.manager.engine.connect() as connection:
            capacity = connection.execute(
                sa.select(m.ItemTemplate.capacity).where(m.ItemTemplate.item_template_id == 2)
            ).scalar_one()
            self.assertEqual(capacity, Decimal("50"))
