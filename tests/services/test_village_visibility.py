"""Player village projections cannot reveal administrative sections or building files."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.application.operations import OperationFactory
from sw_bot.bootstrap.services import create_services
from sw_bot.database import models as db
from sw_bot.interfaces.telegram.handlers import forms
from sw_bot.interfaces.telegram.handlers.village_management import handle_village_management_callback
from sw_bot.interfaces.telegram.handlers.village_views import handle_village_callback
from sw_bot.modules.attachments.service import AttachmentService
from sw_bot.modules.villages.administration import VillageAdministrationService
from sw_bot.shared.errors.common import AccessDeniedError, EntityNotFoundById
from tests.services import test_village_content as fixture
from tests.services.test_attachments import PNG, MemoryDocuments


class VillageVisibilityTests(unittest.IsolatedAsyncioTestCase):
    manager: fixture.SqlManager
    service: fixture.VillageService

    def setUp(self):
        fixture.VillageContentTests.setUp(self)
        self.operations = OperationFactory(self.manager)
        self.admin = VillageAdministrationService(self.operations)
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(db.VillageAdmin).values(user_id=2, village_id=1))
            connection.execute(
                sa.insert(db.BuildingType),
                [
                    dict(building_type_id=1, code="entertainment", name="Развлекательные"),
                    dict(building_type_id=2, code="operational", name="Оперативные"),
                    dict(building_type_id=3, code="farm", name="Фермы"),
                ],
            )
            connection.execute(
                sa.insert(db.VillageBuilding),
                [
                    dict(
                        village_building_id=index,
                        village_id=1,
                        building_type_id=index,
                        name=name,
                        description="Лор здания.",
                        status="active",
                    )
                    for index, name in ((1, "Парк"), (2, "АНБУ"), (3, "Ферма"))
                ],
            )

    async def test_public_card_and_sections_expose_only_the_player_allowlist(self):
        public = await self.service.get_public_card(telegram_id=101, village_id=1)
        self.assertTrue(
            {
                "leader_name",
                "description",
                "building_counts",
                "shinobi_capacity",
                "mission_statistics",
                "farm_count",
                "mine_count",
                "team_count",
                "budget_ryo",
            }.isdisjoint(public.data)
        )
        for section in ("teams", "organizations", "missions", "treasury", "awareness"):
            with self.subTest(section=section), self.assertRaises(AccessDeniedError):
                await self.service.get_section(telegram_id=101, village_id=1, section=section)
        buildings = await self.service.get_section(telegram_id=101, village_id=1, section="buildings")
        self.assertEqual([row["id"] for row in buildings["items"]], [1])
        types = await self.service.get_building_types(telegram_id=101, village_id=1)
        self.assertEqual([row["code"] for row in types["items"]], ["entertainment"])
        with self.assertRaises((AccessDeniedError, EntityNotFoundById)):
            await self.service.get_entry(telegram_id=101, village_id=1, section="buildings", entry_id=2)
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.VillageBuilding)
                .where(db.VillageBuilding.village_building_id == 1)
                .values(status="planned")
            )
        self.assertEqual(
            (await self.service.get_entry(telegram_id=102, village_id=1, section="buildings", entry_id=1))["name"],
            "Парк",
        )
        with self.assertRaises((AccessDeniedError, EntityNotFoundById)):
            await self.service.get_entry(telegram_id=101, village_id=1, section="buildings", entry_id=1)

    async def test_attachment_access_uses_the_same_building_visibility(self):
        files = AttachmentService(self.operations, MemoryDocuments())
        for target_id in (1, 2):
            attachment = await files.upload(
                telegram_id=103,
                target_kind="building",
                target_id=target_id,
                content=PNG,
                filename="photo.png",
                submission_key=f"preview-{target_id}",
            )
            if target_id == 1:
                self.assertEqual(
                    (await files.download(telegram_id=101, attachment_id=attachment.attachment_id)).content, PNG
                )
            else:
                with self.assertRaises(AccessDeniedError):
                    await files.download(telegram_id=101, attachment_id=attachment.attachment_id)

    async def test_only_operational_buildings_accept_staff(self):
        for entry_id in (1, 2, 3):
            editor = await self.admin.get_editor(telegram_id=102, village_id=1, section="buildings", entry_id=entry_id)
            self.assertEqual(editor.get("supports_members"), entry_id == 2)
        editor = await self.admin.get_editor(telegram_id=102, village_id=1, section="buildings", entry_id=1)
        with self.assertRaises(ApplicationValidationError):
            await self.admin.preview_change(
                telegram_id=102,
                village_id=1,
                section="buildings",
                entry_id=1,
                values={"members": [{"character_id": 11, "role": "Сотрудник"}]},
                expected_revision=editor["revision"],
            )

    async def test_effect_and_map_coordinates_are_separate_atomic_fields(self):
        editor = await self.admin.get_editor(telegram_id=102, village_id=1, section="buildings", entry_id=1)
        result = await self.admin.save_change(
            telegram_id=102,
            village_id=1,
            section="buildings",
            entry_id=1,
            values={"effect": "+3 ловкости за пост.", "map_x": 4, "map_y": 8},
            expected_revision=editor["revision"],
            submission_key="map-and-effect",
        )
        self.assertEqual(result["values"]["description"], "Лор здания.")
        with self.assertRaises(ApplicationValidationError):
            await self.admin.preview_change(
                telegram_id=102,
                village_id=1,
                section="buildings",
                entry_id=1,
                values={"map_x": None},
                expected_revision=result["revision"],
            )
        for field in ("parent_building_id", "is_complex"):
            with self.subTest(field=field), self.assertRaises(ApplicationValidationError):
                await self.admin.preview_change(
                    telegram_id=102,
                    village_id=1,
                    section="buildings",
                    entry_id=1,
                    values={field: True},
                    expected_revision=result["revision"],
                )

    async def test_building_card_opens_lore_separately_and_keeps_effect_in_preview(self):
        services = create_services(self.manager, documents=MemoryDocuments())
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.VillageBuilding)
                .where(db.VillageBuilding.village_building_id == 1)
                .values(effect="+3 ловкости за пост.")
            )
        message = SimpleNamespace(answer=AsyncMock())
        await handle_village_callback(message, services, 101, "ventry", ["1", "buildings", "1"])
        text = message.answer.call_args.args[0]
        self.assertIn("+3 ловкости за пост.", text)
        self.assertIn("Развлекательные", text)
        self.assertNotIn("Лор здания.", text)
        labels = [
            button.text for row in message.answer.call_args.kwargs["reply_markup"].inline_keyboard for button in row
        ]
        self.assertIn("Описание", labels)
        self.assertNotIn("Состав", labels)
        await handle_village_callback(message, services, 101, "vbdetail", ["1", "1", "description", "0"])
        self.assertIn("Лор здания.", message.answer.call_args.args[0])

    async def test_map_cell_is_entered_as_one_pair_and_saved_after_preview(self):
        services = create_services(self.manager, documents=MemoryDocuments())
        message = SimpleNamespace(answer=AsyncMock())

        async def choose(label):
            buttons = [
                button for row in message.answer.call_args.kwargs["reply_markup"].inline_keyboard for button in row
            ]
            button = next(button for button in buttons if button.text == label)
            _, action, *parts = button.callback_data.split(":")
            await forms.handle_form_callback(message, services, 102, action, parts)

        async def enter(text):
            message.text = text
            state = await services.conversations.get(telegram_id=102)
            await forms.handle_form_message(message, services, 102, state)

        await handle_village_management_callback(message, services, 102, "vmedit", ["1", "buildings", "1"])
        await choose("Клетка на карте")
        with self.assertRaises(ApplicationValidationError):
            await enter("4")
        await enter("4 8")
        await choose("Предпросмотр")
        await enter("Размещение парка")
        await choose("Сохранить")
        editor = await self.admin.get_editor(telegram_id=102, village_id=1, section="buildings", entry_id=1)
        self.assertEqual((editor["values"]["map_x"], editor["values"]["map_y"]), (4, 8))
