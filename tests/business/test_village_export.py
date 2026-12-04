"""Village exports include the full native snapshot and enforce administrative scope."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import sqlalchemy as sa

from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.interfaces.documents.village import VillageExportRenderer
from sw_bot.modules.villages.exports import VillageExportService
from sw_bot.modules.villages.service import VillageService
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business.storage import SqlManager


class VillageExportTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.villages = VillageService(OperationFactory(self.manager))
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.TelegramUser),
                [{"user_id": i, "telegram_id": 100 + i, "is_superadmin": i == 3} for i in (1, 2, 3)],
            )
            connection.execute(
                sa.insert(db.Village), [{"village_id": i, "code": f"v{i}", "name": f"Деревня {i}"} for i in (1, 2)]
            )
            connection.execute(sa.insert(db.VillageAdmin).values(user_id=2, village_id=1))
            connection.execute(sa.insert(db.BuildingType).values(building_type_id=1, code="farm", name="Ферма"))
            connection.execute(
                sa.insert(db.VillageBuilding),
                [
                    dict(
                        village_building_id=i,
                        village_id=1,
                        building_type_id=1,
                        name=f"Ферма {i}",
                        description="Полное описание",
                        effect="Дополнительные места",
                    )
                    for i in range(1, 56)
                ],
            )
            connection.execute(
                sa.insert(db.VillageDocument).values(
                    village_id=1,
                    import_key="secret",
                    title="Закрытый документ",
                    kind="document",
                    body="Закрытый текст",
                    is_private=True,
                )
            )

    async def test_snapshot_has_every_building_and_closed_document_without_source_files(self):
        data = await self.villages.get_export_data(telegram_id=102, village_id=1)
        self.assertEqual(len(data["buildings"]), 55)
        self.assertEqual(data["documents"][0]["body"], "Закрытый текст")
        self.assertEqual(data["buildings"][-1]["description"], "Полное описание")
        self.assertNotIn("source_storage_key", data["village"])
        self.assertNotIn("attachments", data)

    async def test_only_administrator_of_the_target_village_or_superadmin_can_export(self):
        for telegram_id, village_id in ((101, 1), (102, 2)):
            with self.assertRaises(AccessDeniedError):
                await self.villages.get_export_data(telegram_id=telegram_id, village_id=village_id)
        self.assertEqual(
            (await self.villages.get_export_data(telegram_id=103, village_id=2))["village"]["village_id"], 2
        )

    async def test_delivery_rechecks_rights_after_rendering(self):
        data = await self.villages.get_export_data(telegram_id=102, village_id=1)
        restricted = SimpleNamespace(get_export_data=AsyncMock(side_effect=[data, AccessDeniedError(1, "village")]))
        service = VillageExportService(restricted, Mock(render=lambda *_: b"private data"))
        with self.assertRaises(AccessDeniedError):
            await service.export(telegram_id=102, village_id=1, file_format="json")

    async def test_protected_character_contributes_only_roster_information(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.Character).values(
                    character_id=30, user_id=3, village_id=1, name="Защищённый", status="active", is_active=True
                )
            )
            connection.execute(
                sa.insert(db.Mission).values(
                    mission_id=10,
                    village_id=1,
                    title="Секретная миссия",
                    mission_rank="D",
                    mission_kind="ordinary",
                    status="planned",
                    max_participants=1,
                    created_by_user_id=2,
                    creation_key="private",
                )
            )
            connection.execute(
                sa.insert(db.MissionParticipant).values(
                    mission_id=10, character_id=30, reward_ryo=500, notes="Тайна персонажа"
                )
            )
        data = await self.villages.get_export_data(telegram_id=102, village_id=1)
        self.assertNotIn("notes", data["missions"][0]["participants"][0])
        self.assertNotIn("reward_ryo", data["missions"][0]["participants"][0])
        self.assertNotIn("status", data["shinobi"][0])
        full = await self.villages.get_export_data(telegram_id=103, village_id=1)
        self.assertEqual(full["missions"][0]["participants"][0]["notes"], "Тайна персонажа")

    async def test_json_has_no_ui_page_limit_and_pdf_contains_the_last_building(self):
        from io import BytesIO

        from pypdf import PdfReader

        service = VillageExportService(self.villages, VillageExportRenderer())
        result = await service.export(telegram_id=102, village_id=1, file_format="json")
        self.assertEqual(len(json.loads(result.content)["buildings"]), 55)
        result = await service.export(telegram_id=102, village_id=1)
        self.assertTrue(result.content.startswith(b"%PDF"))
        text = "\n".join(page.extract_text() for page in PdfReader(BytesIO(result.content)).pages)
        self.assertIn("Ферма 55", text)
        self.assertIn("Закрытый текст", text)
