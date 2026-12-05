"""Verify complete decision transactions against a migrated disposable PostgreSQL."""

import asyncio
import os
import unittest
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import create_async_engine

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as m
from sw_bot.modules.characters.queries import CharacterReadService
from sw_bot.modules.dossiers.service import DossierImportService
from sw_bot.modules.identity.service import IdentityService
from sw_bot.modules.workflow.service import WorkflowService
from sw_bot.modules.workflow.storage import add
from tests.business.documents import MemoryDocumentStore
from tests.business.postgres_business import EngineManager
from tests.business.registration import approve_registration
from tests.business.test_inventory_import import instance_snapshot

DSN = os.environ.get("SW_BOT_TEST_DATABASE_DSN")


@unittest.skipUnless(DSN, "requires SW_BOT_TEST_DATABASE_DSN pointing to a disposable migrated database")
class InstanceInventoryImportPostgresTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine(DSN.replace("postgresql://", "postgresql+asyncpg://", 1), pool_size=3)
        self.addAsyncCleanup(self.engine.dispose)
        operations = OperationFactory(EngineManager(self.engine))
        self.identity = IdentityService(operations)
        self.dossiers = DossierImportService(operations, MemoryDocumentStore())
        self.workflow = WorkflowService(operations)
        self.characters = CharacterReadService(operations)
        self.token = uuid4().hex[:12]
        self.player_tg = int(uuid4().hex[:12], 16)
        self.admin_tg = self.player_tg + 1
        self.player = await self.identity.ensure_user(telegram_id=self.player_tg)
        self.admin = await self.identity.ensure_user(telegram_id=self.admin_tg)
        self.snapshot = instance_snapshot()
        self.snapshot["profile"]["name"] += f" {self.token}"
        self.templates = {}
        async with self.engine.begin() as conn:
            await conn.execute(
                sa.update(m.TelegramUser).where(m.TelegramUser.user_id == self.admin.user_id).values(is_superadmin=True)
            )
            village_code = f"import-test-{self.token}"
            village_id = await add(conn, m.Village, code=village_code, name=village_code)
            for name, weight, stackable in (
                ("Дротик", "1", False),
                ("Бинт", "1", True),
                ("Протез", "10", False),
                ("Пусковой механизм", "10", False),
                ("Телескопический механизм", "10", False),
                ("Сенбон", "0.1", True),
                ("Кунай", "1", True),
            ):
                self.templates[name] = await add(
                    conn,
                    m.ItemTemplate,
                    code=f"{self.token}-{len(self.templates)}",
                    name=f"{name} {self.token}",
                    weight=weight,
                    is_stackable=stackable,
                    is_wearable=name == "Протез",
                    is_container=name == "Пусковой механизм",
                    capacity="10" if name == "Пусковой механизм" else None,
                    projectiles_per_unit="0.1" if name == "Сенбон" else "1" if name == "Кунай" else None,
                    sealing_size_class="small",
                )
            await add(
                conn,
                m.ContainerProfile,
                item_template_id=self.templates["Пусковой механизм"],
                storage_kind="physical",
                capacity_unit="projectile",
            )
            for name in ("Пусковой механизм", "Телескопический механизм"):
                await add(
                    conn,
                    m.PuppetComponentProfile,
                    item_template_id=self.templates[name],
                    component_kind="mechanism",
                    slot_cost=1,
                    mount_scope="limb",
                )
            for name, rank in (("Хранилище снаряжения", "A"), ("Искра", "C"), ("Печать атакующей техники", "C")):
                await add(
                    conn,
                    m.CombatTechnique,
                    name=f"{name} {self.token}",
                    rank=rank,
                    technique_type="attack" if name == "Искра" else "special",
                )
        self.snapshot["profile"]["village"] = village_code
        await approve_registration(
            operations, telegram_id=self.player_tg, reviewer_telegram_id=self.admin_tg, village_id=village_id
        )
        for item in self.snapshot["inventory"]:
            item["catalog_name"] = f"{item.get('catalog_name') or item['name']} {self.token}"
            for section, fields in (
                ("sealing_profile", ("sealing_technique",)),
                ("sealed_technique", ("technique", "sealing_technique")),
            ):
                nested = item.get(section)
                if not nested:
                    continue
                for field in fields:
                    if nested[field]:
                        nested[field]["name"] += f" {self.token}"
                if section == "sealed_technique":
                    nested["sealed_by"] = f"{self.snapshot['profile']['name']} (Нин=3)"

    async def submit(self):
        draft = await self.dossiers.start_import(telegram_id=self.player_tg)
        draft = await self.dossiers.add_source(
            telegram_id=self.player_tg, draft_id=draft.draft_id, text=f"Имя: {self.snapshot['profile']['name']}"
        )
        await self.dossiers.update_draft(
            telegram_id=self.player_tg, draft_id=draft.draft_id, snapshot=self.snapshot, expected_revision=draft.version
        )
        return await self.dossiers.submit_import(telegram_id=self.player_tg, draft_id=draft.draft_id)

    async def test_concurrent_approval_materializes_once_with_separate_weight_and_slot_units(self):
        request = await self.submit()
        accepted = await asyncio.gather(
            *[self.workflow.approve_request(telegram_id=self.admin_tg, request_id=request.request_id) for _ in range(2)]
        )
        character_id = accepted[0].result_character_id
        self.assertEqual(character_id, accepted[1].result_character_id)
        dossier = await self.characters.get_dossier(telegram_id=self.player_tg, character_id=character_id)
        projection = dossier.sections["inventory"]
        host_view = next(item for item in projection if item["item_template_id"] == self.templates["Протез"])
        self.assertEqual(2, host_view["mount_host"]["slots_used"])
        carrier_view = next(
            item for item in projection if item["sealing_profile"] and item["sealing_profile"]["allows_items"]
        )
        self.assertEqual("Предметные печати", carrier_view["sealing_profile"]["source_feature_name"])
        self.assertEqual(self.snapshot["profile"]["name"], carrier_view["sealing_profile"]["allowed_character_name"])
        filled_view = next(item for item in projection if item["sealed_technique"])
        self.assertEqual(f"Искра {self.token}", filled_view["sealed_technique"]["technique"]["name"])
        modified_view = next(item for item in projection if item["modifications"])
        self.assertEqual(1, modified_view["weight"])
        async with self.engine.connect() as conn:
            items = (
                (await conn.execute(sa.select(m.InventoryItem).where(m.InventoryItem.character_id == character_id)))
                .mappings()
                .all()
            )
            host = next(item for item in items if item["item_template_id"] == self.templates["Протез"])
            carrier = next(item for item in items if item["inventory_item_id"] == carrier_view["inventory_item_id"])
            # Catalog mass stays independent from the launcher's projectile capacity units.
            for item_id, expected in ((host["inventory_item_id"], 38), (carrier["inventory_item_id"], 1)):
                load = (
                    await conn.execute(sa.text("SELECT inventory.inventory_item_load(:id,false)"), {"id": item_id})
                ).scalar_one()
                self.assertEqual(expected, load)
            for model, expected in (
                (m.InstanceSealingProfile, 2),
                (m.ItemMountInstallation, 2),
                (m.SealedItem, 1),
                (m.SealedTechnique, 1),
                (m.ItemModification, 2),
            ):
                self.assertEqual(
                    expected,
                    (
                        await conn.execute(
                            sa.select(sa.func.count())
                            .select_from(model)
                            .where(model.source_request_id == request.request_id)
                        )
                    ).scalar_one(),
                )
            self.assertEqual(
                0,
                (
                    await conn.execute(
                        sa.select(sa.func.count())
                        .select_from(m.CharacterCombatTechnique)
                        .where(m.CharacterCombatTechnique.character_id == character_id)
                    )
                ).scalar_one(),
            )
            self.assertFalse(
                (
                    await conn.execute(
                        sa.select(m.ItemTemplate.is_container).where(
                            m.ItemTemplate.item_template_id == self.templates["Дротик"]
                        )
                    )
                ).scalar_one()
            )
            self.assertEqual(
                1,
                (
                    await conn.execute(
                        sa.select(sa.func.count())
                        .select_from(m.NotificationOutbox)
                        .where(
                            m.NotificationOutbox.request_id == request.request_id,
                            m.NotificationOutbox.event_type == "request_approved",
                        )
                    )
                ).scalar_one(),
            )

    async def test_capacity_error_rolls_back_the_entire_decision(self):
        self.snapshot["inventory"][1]["quantity"] = "11"
        request = await self.submit()
        with self.assertRaises(ApplicationValidationError):
            await self.workflow.approve_request(telegram_id=self.admin_tg, request_id=request.request_id)
        await self.assert_pending_without_accepted_data(request.request_id)

    async def test_talent_without_an_operation_cannot_be_approved(self):
        self.snapshot["inventory"][-1]["sealed_technique"].update(source_feature_key="talent-1", sealing_technique=None)
        request = await self.submit()
        preview = await self.workflow.preview_decision(telegram_id=self.admin_tg, request_id=request.request_id)
        self.assertFalse(preview.can_approve)
        with self.assertRaises(ApplicationValidationError):
            await self.workflow.approve_request(telegram_id=self.admin_tg, request_id=request.request_id)
        await self.assert_pending_without_accepted_data(request.request_id)

    async def test_talent_with_operation_accepts_one_use_and_rejects_craft_coexistence(self):
        self.snapshot["inventory"][-1]["sealed_technique"].update(source_feature_key="talent-1")
        request = await self.submit()
        accepted = await self.workflow.approve_request(telegram_id=self.admin_tg, request_id=request.request_id)
        async with self.engine.connect() as conn:
            filling = (
                (
                    await conn.execute(
                        sa.select(m.SealedTechnique).where(m.SealedTechnique.source_request_id == request.request_id)
                    )
                )
                .mappings()
                .one()
            )
            feature = (
                await conn.execute(
                    sa.select(m.CharacterFeature.feature_id).where(
                        m.CharacterFeature.character_id == accepted.result_character_id
                    )
                )
            ).scalar_one()
            self.assertEqual(feature, filling["source_feature_id"])
            self.assertIsNotNone(filling["sealing_technique_id"])
        view = await self.characters.get_dossier(telegram_id=self.player_tg, character_id=accepted.result_character_id)
        projected = next(item["sealed_technique"] for item in view.sections["inventory"] if item["sealed_technique"])
        self.assertEqual(1, projected["remaining_uses"])
        with self.assertRaises(sa.exc.DBAPIError):
            async with self.engine.begin() as conn:
                await add(
                    conn,
                    m.ItemModification,
                    inventory_item_id=filling["container_item_id"],
                    modification_type="craft",
                    name="Permanent",
                    description="Half power craft",
                )
        async with self.engine.begin() as conn:
            await conn.execute(
                sa.update(m.SealedTechnique)
                .where(m.SealedTechnique.sealed_technique_id == filling["sealed_technique_id"])
                .values(consumed_at=sa.func.clock_timestamp())
            )
        view = await self.characters.get_dossier(telegram_id=self.player_tg, character_id=accepted.result_character_id)
        self.assertFalse(any(item["sealed_technique"] for item in view.sections["inventory"]))

    async def test_mount_overflow_rolls_back_features_and_personal_profiles(self):
        self.snapshot["inventory"][3]["mount_host"]["slot_capacity"] = 1
        request = await self.submit()
        with self.assertRaises(ApplicationValidationError):
            await self.workflow.approve_request(telegram_id=self.admin_tg, request_id=request.request_id)
        await self.assert_pending_without_accepted_data(request.request_id)

    async def assert_pending_without_accepted_data(self, request_id):
        async with self.engine.connect() as conn:
            self.assertEqual(
                "pending",
                (
                    await conn.execute(sa.select(m.Request.status).where(m.Request.request_id == request_id))
                ).scalar_one(),
            )
            self.assertEqual(
                0,
                (
                    await conn.execute(
                        sa.select(sa.func.count())
                        .select_from(m.Character)
                        .where(m.Character.creation_request_id == request_id)
                    )
                ).scalar_one(),
            )
            for model in (
                m.InstanceSealingProfile,
                m.ItemMountHost,
                m.ItemMountInstallation,
                m.SealedItem,
                m.SealedTechnique,
                m.InventoryItem,
                m.ApprovedDossier,
            ):
                key = model.request_id if model is m.ApprovedDossier else model.source_request_id
                self.assertEqual(
                    0,
                    (
                        await conn.execute(sa.select(sa.func.count()).select_from(model).where(key == request_id))
                    ).scalar_one(),
                )
            self.assertEqual(
                0,
                (
                    await conn.execute(
                        sa.select(sa.func.count())
                        .select_from(m.NotificationOutbox)
                        .where(
                            m.NotificationOutbox.request_id == request_id,
                            m.NotificationOutbox.event_type == "request_approved",
                        )
                    )
                ).scalar_one(),
            )


if __name__ == "__main__":
    unittest.main()
