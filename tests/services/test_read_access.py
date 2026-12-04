"""Read projections respect ownership and the current village boundary."""

import importlib
import unittest
from contextlib import asynccontextmanager
from unittest.mock import Mock, patch

from sqlalchemy import inspect, text

from sw_bot.application.operations import OperationFactory
from sw_bot.config import SWAPIConfig
from sw_bot.database.manager import PostgresConnectionManager
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business.storage import SqlManager


class ReadAccessFixture(unittest.IsolatedAsyncioTestCase):
    extra_tables = ()

    def setUp(self):
        self.engine = SqlManager(
            table_names=(
                "auth.telegram_users",
                "auth.village_admins",
                "villages.villages",
                "shinobi.characters",
                "shinobi.ranks",
                "shinobi.clans",
                "shinobi.teams",
                "villages.building_types",
                "villages.village_buildings",
                "villages.village_mission_statistics",
                *self.extra_tables,
            )
        ).engine
        self.addCleanup(self.engine.dispose)
        with self.engine.begin() as connection:
            for statement in (
                "INSERT INTO telegram_users(user_id,telegram_id,is_blocked,is_superadmin) "
                "VALUES(1,101,0,0),(2,102,0,0),(3,103,0,1),(4,104,0,0)",
                "INSERT INTO village_admins(user_id,village_id) VALUES(2,7)",
                "INSERT INTO villages(village_id,name,code,description,status,budget_ryo) "
                "VALUES(7,'Leaf','konoha','Public description','active',999),(8,'Sand','suna','Other','active',456)",
                "INSERT INTO characters(character_id,user_id,name,village_id,status,is_active,profile_version) "
                "VALUES(11,1,'Own',7,'active',1,1),(12,4,'Foreign',7,'active',1,1)",
            ):
                connection.execute(text(statement))
        self.manager = PostgresConnectionManager(SWAPIConfig.get_example().db.master, None, Mock())
        self.connection_patch = patch.object(self.manager, "get_connection", self.connection)
        self.connection_patch.start()
        self.addCleanup(self.connection_patch.stop)
        self.operations = OperationFactory(self.manager)

    @asynccontextmanager
    async def connection(self):
        with self.engine.connect().execution_options(
            schema_translate_map={"auth": None, "shinobi": None, "villages": None, "workflow": None, "inventory": None}
        ) as real:

            class Adapter:
                @asynccontextmanager
                async def begin(self):
                    with real.begin():
                        yield self

                async def execute(self, statement, *args, **kwargs):
                    return real.execute(statement, *args, **kwargs)

            yield Adapter()

    def reader(self):
        module = importlib.import_module("sw_bot.modules.characters.queries")
        return module.CharacterReadService(self.operations)


class ReadAccessTests(ReadAccessFixture):

    def test_base_fixture_leaves_workflow_tables_to_specialized_suites(self):
        tables = set(inspect(self.engine).get_table_names())
        self.assertTrue({"villages", "characters", "village_buildings"}.issubset(tables))
        self.assertTrue({"workflow_drafts", "notification_outbox"}.isdisjoint(tables))

    async def test_visible_list_is_scoped_and_does_not_expose_foreign_characters(self):
        reader = self.reader()
        own = await reader.list_visible(telegram_id=101)
        village = await reader.list_visible(telegram_id=102)
        all_characters = await reader.list_visible(telegram_id=103)
        self.assertEqual([11], [item.character_id for item in own])
        self.assertEqual([11, 12], [item.character_id for item in village])
        self.assertEqual([11, 12], [item.character_id for item in all_characters])
        with self.assertRaises(AccessDeniedError):
            await reader.get_dossier(telegram_id=101, character_id=12)

    async def test_village_transfer_revokes_previous_admin_access(self):
        reader = self.reader()
        with self.engine.begin() as connection:
            connection.execute(text("UPDATE characters SET village_id=8 WHERE character_id=12"))
        self.assertEqual([11], [item.character_id for item in await reader.list_visible(telegram_id=102)])
        with self.assertRaises(AccessDeniedError):
            await reader.get_dossier(telegram_id=102, character_id=12)

    async def test_current_character_does_not_depend_on_selected_flag(self):
        with self.engine.begin() as connection:
            connection.execute(text("UPDATE characters SET is_active=0 WHERE character_id=11"))
        self.assertEqual(11, (await self.reader().get_current(telegram_id=101)).character_id)

    async def test_public_village_projection_has_no_budget(self):
        module = importlib.import_module("sw_bot.modules.villages.service")
        service = module.VillageService(self.operations)
        village = await service.get_my_village(telegram_id=101)
        self.assertEqual(7, village.village_id)
        self.assertNotIn("budget_ryo", village.data)
        with self.assertRaises(AccessDeniedError):
            await service.get_public_card(telegram_id=101, village_id=8)
        with self.assertRaises(AccessDeniedError):
            await service.get_admin_details(telegram_id=101, village_id=7)


if __name__ == "__main__":
    unittest.main()
