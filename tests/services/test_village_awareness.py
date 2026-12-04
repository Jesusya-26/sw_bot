"""Read awareness by target name without exposing excluded village pairs."""

import unittest

import sqlalchemy as sa

from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.interfaces.telegram.handlers.navigation import describe
from sw_bot.modules.dossiers.parser import parse_dossier
from sw_bot.modules.villages.service import VillageService
from tests.business.storage import SqlManager


class VillageAwarenessViewTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.service = VillageService(OperationFactory(self.manager))
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(db.TelegramUser).values(user_id=1, telegram_id=101, is_superadmin=True))
            connection.execute(
                sa.insert(db.Village),
                [
                    {"village_id": 1, "code": "konoha", "name": "Коноха"},
                    {"village_id": 2, "code": "iwa", "name": "Ива"},
                    {"village_id": 3, "code": "suna", "name": "Суна"},
                    {"village_id": 4, "code": "shiga", "name": "Шигакуре"},
                ],
            )
            connection.execute(
                sa.insert(db.VillageAwareness),
                [
                    {"source_village_id": 1, "target_village_id": 2, "value": 4},
                    {"source_village_id": 1, "target_village_id": 4, "value": 0},
                    {"source_village_id": 1, "target_village_id": 3, "value": 0},
                    {"source_village_id": 3, "target_village_id": 1, "value": 0},
                ],
            )

    async def test_admin_card_names_targets_and_omits_suna(self):
        view = await self.service.get_admin_details(telegram_id=101, village_id=1)
        self.assertEqual(
            [("Ива", 4), ("Шигакуре", 0)], [(item["target_name"], item["value"]) for item in view.data["awareness"]]
        )
        rendered = describe({"awareness": view.data["awareness"]})
        self.assertIn("Ива: 4/10", rendered)
        self.assertIn("Шигакуре: 0/10", rendered)
        self.assertNotIn("target_name", rendered)
        self.assertNotIn("Суна", rendered)
        suna = await self.service.get_admin_details(telegram_id=101, village_id=3)
        self.assertEqual([], suna.data["awareness"])

    def test_parser_accepts_both_shiga_names(self):
        for village in ("Шига", "Шигакуре"):
            with self.subTest(village=village):
                snapshot = parse_dossier(f"ИМЯ: Тест\nДеревня: {village}").candidates[0]
                self.assertEqual("shiga", snapshot.profile["village"])
