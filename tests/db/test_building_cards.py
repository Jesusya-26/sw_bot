"""Building placement and operational staff constraints on disposable PostgreSQL."""

import unittest

import asyncpg
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import create_async_engine

from sw_bot.application.operations import OperationFactory
from sw_bot.modules.villages.administration import VillageAdministrationService
from sw_bot.modules.villages.service import VillageService
from tests.db import test_attachments as fixture


@unittest.skipUnless(fixture.DSN, "requires disposable SW_ATTACHMENTS_TEST_URL")
class BuildingCardPostgresTests(unittest.IsolatedAsyncioTestCase):
    name: str
    url: URL
    asyncSetUp = fixture.AttachmentPostgresTests.asyncSetUp
    asyncTearDown = fixture.AttachmentPostgresTests.asyncTearDown
    upgrade = fixture.AttachmentPostgresTests.upgrade

    async def test_map_pair_and_staff_survive_valid_type_changes_atomically(self):
        await self.upgrade("head")
        connection = await asyncpg.connect(fixture.DSN, database=self.name)
        try:
            await connection.execute(
                "INSERT INTO auth.telegram_users(telegram_id,is_superadmin) VALUES(111,true),(222,false)"
            )
            village = await connection.fetchval("SELECT village_id FROM villages.villages WHERE code='konoha'")
            user = await connection.fetchval("SELECT user_id FROM auth.telegram_users WHERE telegram_id=222")
            character = await connection.fetchval(
                "INSERT INTO shinobi.characters(user_id,village_id,name,status) "
                "VALUES($1,$2,'Участник','active') RETURNING character_id",
                user,
                village,
            )
            types = dict(await connection.fetch("SELECT code,building_type_id FROM villages.building_types"))
        finally:
            await connection.close()
        engine = create_async_engine(self.url)
        admin = VillageAdministrationService(OperationFactory(fixture.PostgresManager(engine)))
        read = VillageService(OperationFactory(fixture.PostgresManager(engine)))
        try:
            editor = await admin.get_editor(telegram_id=111, village_id=village, section="buildings")
            created = await admin.save_change(
                telegram_id=111,
                village_id=village,
                section="buildings",
                values={
                    "name": "Отдел",
                    "description": "Лор отдела.",
                    "effect": "Эффект отдела.",
                    "building_type_id": types["operational"],
                    "status": "active",
                    "map_x": 2,
                    "map_y": 4,
                    "members": [{"character_id": character, "role": "Сотрудник"}],
                },
                expected_revision=editor["revision"],
                submission_key="create",
            )
            public_positions = await read.get_section(telegram_id=222, village_id=village, section="map")
            self.assertEqual([], public_positions["items"])
            self.assertEqual("public", public_positions["visibility"])
            positions = await read.get_section(telegram_id=111, village_id=village, section="map")
            self.assertEqual([(row["map_x"], row["map_y"]) for row in positions["items"]], [(2, 4)])
            connection = await asyncpg.connect(fixture.DSN, database=self.name)
            try:
                with self.assertRaises(asyncpg.CheckViolationError):
                    await connection.execute(
                        "UPDATE villages.village_buildings SET map_y=NULL WHERE village_building_id=$1",
                        created["entry_id"],
                    )
                with self.assertRaises(asyncpg.RaiseError):
                    async with connection.transaction():
                        await connection.execute(
                            "UPDATE villages.village_buildings SET building_type_id=$1 WHERE village_building_id=$2",
                            types["entertainment"],
                            created["entry_id"],
                        )
            finally:
                await connection.close()
            changed = await admin.save_change(
                telegram_id=111,
                village_id=village,
                section="buildings",
                entry_id=created["entry_id"],
                values={"building_type_id": types["entertainment"]},
                expected_revision=created["revision"],
                submission_key="convert",
            )
            self.assertEqual(changed["values"]["members"], [])
            self.assertFalse(changed["supports_members"])
            entry = await read.get_entry(
                telegram_id=222, village_id=village, section="buildings", entry_id=created["entry_id"]
            )
            self.assertEqual(entry["effect"], "Эффект отдела.")
            self.assertEqual(entry["body"], "Лор отдела.")
            self.assertNotIn("map_x", entry)
            self.assertNotIn("members", entry)
        finally:
            await engine.dispose()
