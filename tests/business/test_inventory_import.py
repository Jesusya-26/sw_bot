"""Exercise accepted instance capabilities through the ordinary import workflow."""

import unittest
from copy import deepcopy

import sqlalchemy as sa

from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as m
from sw_bot.modules.characters.queries import CharacterReadService
from sw_bot.modules.dossiers.service import DossierImportService
from sw_bot.modules.workflow.service import WorkflowService
from tests.business.documents import MemoryDocumentStore
from tests.business.registration import seed_approved_registration
from tests.business.storage import SqlManager


def technique_reference(name, rank):
    return {"name": name, "rank": rank, "technique_type": None, "description": None}


def sealing_profile(*, equipment=False):
    return {
        "source_feature_key": "talent-1",
        "allowed_character": "self",
        "carrier_size_class": "small",
        "equivalent_paper_grade": "sheet",
        "capacity": "10",
        "capacity_mode": "bounded",
        "compartment_count": 1,
        "allows_items": equipment,
        "allows_artifacts": False,
        "allows_characters": False,
        "allows_remains": False,
        "allows_techniques": not equipment,
        "supports_stasis": False,
        "max_technique_rank": "C" if not equipment else None,
        "technique_specialization": "attack" if not equipment else None,
        "max_occupants": None,
        "sealing_technique": technique_reference("Хранилище снаряжения", "A") if equipment else None,
    }


def instance_snapshot():
    """Return a small fictional dossier, without copying a player's document."""

    def item(key, name, **values):
        return {"key": key, "name": name, "quantity": "1", "location": "carried", **values}

    return {
        "schema_version": 2,
        "profile": {"name": "Тестовый шиноби", "village": "konoha", "rank": "genin"},
        "features": [
            {
                "key": "talent-1",
                "name": "Предметные печати",
                "feature_type": "unique_talent",
                "description": "Подтверждённое личное правило носителя.",
                "is_active": True,
            }
        ],
        "inventory": [
            item(
                "carrier",
                "Дротик с личным хранилищем",
                catalog_name="Дротик",
                sealing_profile=sealing_profile(equipment=True),
            ),
            item("cargo", "Бинт", parent_key="carrier", location=None, placement_kind="sealed", quantity="6"),
            item("ordinary", "Дротик"),
            item(
                "host",
                "Протез",
                location="equipped",
                equipment_slot="left_arm",
                mount_host={"slot_capacity": 2, "part_kind": "limb", "material_code": None},
            ),
            item(
                "launcher",
                "Пусковой механизм",
                parent_key="host",
                location=None,
                placement_kind="mounted",
                is_container=True,
                capacity="10",
            ),
            item("telescope", "Телескопический механизм", parent_key="host", location=None, placement_kind="mounted"),
            item("senbon", "Сенбон", parent_key="launcher", location=None, placement_kind="stored", quantity="50"),
            item(
                "kunai",
                "Кунай с печатью",
                catalog_name="Кунай",
                parent_key="launcher",
                location=None,
                placement_kind="stored",
                quantity="2",
                unit_weight="2",
                modifications=[
                    {"name": "Взрывная печать", "modification_type": "seal", "description": "Прикреплённая печать."}
                ],
            ),
            item("other-kunai", "Кунай", parent_key="launcher", location=None, placement_kind="stored"),
            item(
                "filling",
                "Дротик с готовой техникой",
                catalog_name="Дротик",
                sealing_profile=sealing_profile(),
                sealed_technique={
                    "technique": technique_reference("Искра", "C"),
                    "sealing_technique": technique_reference("Печать атакующей техники", "C"),
                    "sealed_by": "Тестовый шиноби (Нин=3)",
                },
            ),
        ],
    }


class InstanceInventoryImportTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.operations = OperationFactory(self.manager)
        self.dossiers = DossierImportService(self.operations, MemoryDocumentStore())
        self.workflow = WorkflowService(self.operations)
        with self.manager.engine.begin() as conn:
            conn.execute(
                sa.insert(m.TelegramUser),
                [{"user_id": 1, "telegram_id": 101}, {"user_id": 2, "telegram_id": 102, "is_superadmin": True}],
            )
            # Explicitly set the role: heterogeneous executemany mappings use first-row keys.
            conn.execute(sa.update(m.TelegramUser).where(m.TelegramUser.user_id == 2).values(is_superadmin=True))
            conn.execute(sa.insert(m.Village).values(village_id=7, code="konoha", name="Коноха"))
            conn.execute(sa.insert(m.Rank).values(rank_id=1, code="genin", name="Генин", sort_order=1))
            seed_approved_registration(conn, owner_user_id=1, village_id=7, reviewer_user_id=2)
            templates = [
                ("Дротик", "1", False),
                ("Бинт", "1", True),
                ("Протез", "10", False),
                ("Пусковой механизм", "10", False),
                ("Телескопический механизм", "10", False),
                ("Сенбон", "0.1", True),
                ("Кунай", "1", True),
            ]
            for index, (name, weight, stackable) in enumerate(templates, 1):
                conn.execute(
                    sa.insert(m.ItemTemplate).values(
                        item_template_id=index,
                        code=f"item-{index}",
                        name=name,
                        is_wearable=name == "Протез",
                        weight=weight,
                        is_stackable=stackable,
                        is_container=name == "Пусковой механизм",
                        capacity="10" if name == "Пусковой механизм" else None,
                        projectiles_per_unit="0.1" if name == "Сенбон" else "1" if name == "Кунай" else None,
                        sealing_size_class="small",
                    )
                )
            conn.execute(
                sa.insert(m.ContainerProfile).values(
                    item_template_id=4, storage_kind="physical", capacity_unit="projectile"
                )
            )
            for template in (4, 5):
                conn.execute(
                    sa.insert(m.PuppetComponentProfile).values(
                        item_template_id=template, component_kind="mechanism", slot_cost=1, mount_scope="limb"
                    )
                )
            for index, (name, rank) in enumerate(
                (("Хранилище снаряжения", "A"), ("Искра", "C"), ("Печать атакующей техники", "C")), 1
            ):
                conn.execute(
                    sa.insert(m.CombatTechnique).values(
                        combat_technique_id=index,
                        name=name,
                        rank=rank,
                        technique_type="attack" if name == "Искра" else "special",
                    )
                )

    async def submit(self, snapshot=None):
        draft = await self.dossiers.start_import(telegram_id=101)
        draft = await self.dossiers.add_source(telegram_id=101, draft_id=draft.draft_id, text="Имя: Тестовый шиноби")
        await self.dossiers.update_draft(
            telegram_id=101,
            draft_id=draft.draft_id,
            snapshot=snapshot or instance_snapshot(),
            expected_revision=draft.version,
        )
        return await self.dossiers.submit_import(telegram_id=101, draft_id=draft.draft_id)

    async def test_approval_materializes_provenance_mounts_receipts_and_concrete_modified_items(self):
        request = await self.submit()
        accepted = await self.workflow.approve_request(telegram_id=102, request_id=request.request_id)
        retry = await self.workflow.approve_request(telegram_id=102, request_id=request.request_id)
        self.assertEqual(accepted.result_character_id, retry.result_character_id)
        with self.manager.engine.connect() as conn:
            self.assertEqual(
                2, conn.execute(sa.select(sa.func.count()).select_from(m.InstanceSealingProfile)).scalar_one()
            )
            self.assertEqual(
                2, conn.execute(sa.select(sa.func.count()).select_from(m.ItemMountInstallation)).scalar_one()
            )
            self.assertEqual(1, conn.execute(sa.select(sa.func.count()).select_from(m.SealedItem)).scalar_one())
            self.assertEqual(1, conn.execute(sa.select(sa.func.count()).select_from(m.SealedTechnique)).scalar_one())
            self.assertEqual(
                0, conn.execute(sa.select(sa.func.count()).select_from(m.CharacterCombatTechnique)).scalar_one()
            )
            self.assertEqual(2, conn.execute(sa.select(sa.func.count()).select_from(m.ItemModification)).scalar_one())
            self.assertEqual(7, conn.execute(sa.select(sa.func.count()).select_from(m.ItemTemplate)).scalar_one())
            self.assertEqual(2, conn.execute(sa.select(m.DossierImport.schema_version)).scalar_one())
            profile = conn.execute(sa.select(m.InstanceSealingProfile)).mappings().first()
            self.assertEqual(accepted.result_character_id, profile["allowed_character_id"])
            self.assertEqual(
                conn.execute(sa.select(m.CharacterFeature.feature_id)).scalar_one(), profile["source_feature_id"]
            )

    async def test_equipped_item_without_a_descriptive_slot_can_be_reviewed_and_materialized(self):
        snapshot = instance_snapshot()
        snapshot["inventory"][3].pop("equipment_slot")
        request = await self.submit(snapshot)
        preview = await self.workflow.preview_decision(telegram_id=102, request_id=request.request_id)
        self.assertTrue(preview.can_approve, preview.issues)
        accepted = await self.workflow.approve_request(telegram_id=102, request_id=request.request_id)
        with self.manager.engine.connect() as conn:
            host = (
                conn.execute(
                    sa.select(m.InventoryItem).where(
                        m.InventoryItem.character_id == accepted.result_character_id,
                        m.InventoryItem.item_template_id == 3,
                    )
                )
                .mappings()
                .one()
            )
            self.assertEqual("equipped", host["location"])
            self.assertIsNone(host["equipment_slot"])
            self.assertNotIn("unit_weight", host)
            self.assertEqual(
                2, conn.execute(sa.select(sa.func.count()).select_from(m.ItemMountInstallation)).scalar_one()
            )

    async def test_personal_capacity_never_changes_the_catalog_definition(self):
        request = await self.submit()
        await self.workflow.approve_request(telegram_id=102, request_id=request.request_id)
        with self.manager.engine.connect() as conn:
            template = (
                conn.execute(sa.select(m.ItemTemplate).where(m.ItemTemplate.item_template_id == 1)).mappings().one()
            )
            self.assertFalse(template["is_container"])
            self.assertIsNone(template["capacity"])

    async def test_talent_payload_without_an_operation_cannot_be_approved(self):
        snapshot = instance_snapshot()
        snapshot["inventory"][-1]["sealed_technique"].update(source_feature_key="talent-1", sealing_technique=None)
        request = await self.submit(snapshot)
        preview = await self.workflow.preview_decision(telegram_id=102, request_id=request.request_id)
        self.assertFalse(preview.can_approve)
        with self.manager.engine.connect() as conn:
            self.assertEqual(0, conn.execute(sa.select(sa.func.count()).select_from(m.Character)).scalar_one())
            self.assertEqual(0, conn.execute(sa.select(sa.func.count()).select_from(m.SealedTechnique)).scalar_one())

    async def test_talent_payload_persists_its_feature_and_actual_operation_for_one_use(self):
        snapshot = instance_snapshot()
        filling = snapshot["inventory"][-1]["sealed_technique"]
        filling.update(source_feature_key="talent-1")
        request = await self.submit(snapshot)
        accepted = await self.workflow.approve_request(telegram_id=102, request_id=request.request_id)
        with self.manager.engine.connect() as conn:
            filling = conn.execute(sa.select(m.SealedTechnique)).mappings().one()
            feature_id = conn.execute(sa.select(m.CharacterFeature.feature_id)).scalar_one()
            self.assertEqual(feature_id, filling["source_feature_id"])
            self.assertEqual(3, filling["sealing_technique_id"])
            self.assertIsNone(filling["consumed_at"])
            self.assertEqual(accepted.result_character_id, filling["sealed_by_character_id"])
            self.assertEqual(
                0, conn.execute(sa.select(sa.func.count()).select_from(m.CharacterCombatTechnique)).scalar_one()
            )
        view = await CharacterReadService(self.operations).get_dossier(
            telegram_id=101, character_id=accepted.result_character_id
        )
        filling = next(item["sealed_technique"] for item in view.sections["inventory"] if item["sealed_technique"])
        self.assertEqual("Предметные печати", filling["source_feature_name"])
        self.assertEqual(feature_id, filling["source_feature_id"])
        self.assertEqual(1, filling["remaining_uses"])

    async def test_accepted_craft_persists_permanent_half_power_without_changing_the_draft(self):
        snapshot = instance_snapshot()
        snapshot["inventory"][2]["modifications"] = [
            {"name": "Прочность", "modification_type": "craft", "description": "Работа мастера", "properties": {}}
        ]
        original = deepcopy(snapshot)
        request = await self.submit(snapshot)
        await self.workflow.approve_request(telegram_id=102, request_id=request.request_id)
        with self.manager.engine.connect() as conn:
            craft = (
                conn.execute(sa.select(m.ItemModification).where(m.ItemModification.modification_type == "craft"))
                .mappings()
                .one()
            )
            self.assertEqual({"permanent": True, "power_multiplier": "0.5"}, craft["properties"])
        self.assertEqual(original, snapshot)

    async def test_identically_filled_leaf_group_creates_separate_carriers_and_fillings(self):
        snapshot = instance_snapshot()
        snapshot["inventory"][-1]["quantity"] = "2"
        request = await self.submit(snapshot)
        await self.workflow.approve_request(telegram_id=102, request_id=request.request_id)
        with self.manager.engine.connect() as conn:
            self.assertEqual(
                3, conn.execute(sa.select(sa.func.count()).select_from(m.InstanceSealingProfile)).scalar_one()
            )
            self.assertEqual(2, conn.execute(sa.select(sa.func.count()).select_from(m.SealedTechnique)).scalar_one())
            self.assertEqual(
                0, conn.execute(sa.select(sa.func.count()).select_from(m.CharacterCombatTechnique)).scalar_one()
            )

    async def test_incomplete_personal_rule_is_rejected_before_creation(self):
        snapshot = deepcopy(instance_snapshot())
        snapshot["inventory"][0]["sealing_profile"]["source_feature_key"] = None
        request = await self.submit(snapshot)
        preview = await self.workflow.preview_decision(telegram_id=102, request_id=request.request_id)
        self.assertFalse(preview.can_approve)
        with self.manager.engine.connect() as conn:
            self.assertEqual(0, conn.execute(sa.select(sa.func.count()).select_from(m.Character)).scalar_one())

    async def test_modified_fractional_group_cannot_be_approved(self):
        snapshot = instance_snapshot()
        snapshot["inventory"][7]["quantity"] = "1.5"
        request = await self.submit(snapshot)
        preview = await self.workflow.preview_decision(telegram_id=102, request_id=request.request_id)
        self.assertFalse(preview.can_approve)
        self.assertTrue(any("целое количество" in issue for issue in preview.issues))

    async def test_excessive_expansion_rolls_back_the_new_character(self):
        from sw_bot.application.errors import ApplicationValidationError

        snapshot = instance_snapshot()
        snapshot["inventory"][7]["quantity"] = "10001"
        request = await self.submit(snapshot)
        with self.assertRaises(ApplicationValidationError):
            await self.workflow.approve_request(telegram_id=102, request_id=request.request_id)
        with self.manager.engine.connect() as conn:
            self.assertEqual(0, conn.execute(sa.select(sa.func.count()).select_from(m.Character)).scalar_one())


if __name__ == "__main__":
    unittest.main()
