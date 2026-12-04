"""Resolve full social catalog rules for draft cards without modifying submissions."""

import unittest
from copy import deepcopy

import sqlalchemy as sa

from sw_bot.application.operations import OperationFactory
from sw_bot.database.models import SocialTechnique, TelegramUser
from sw_bot.modules.catalogs.service import CatalogService
from tests.business.storage import SqlManager


class SocialTechniqueViewTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(TelegramUser).values(telegram_id=101))
        self.service = CatalogService(OperationFactory(self.manager), None)

    async def test_unique_social_match_adds_full_rules_without_rewriting_the_draft(self):
        source = "Лесть — (Защитная)\nПодготовка: Нет\nОЗ: Харизма\nЭффект: Полное правило.\nОграничения: Нет."
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(SocialTechnique).values(name="Лесть", category="defense", description=source))
        submitted = [{"kind": "social", "name": "  ЛЕСТЬ  ", "description": "Краткий текст игрока."}]
        before = deepcopy(submitted)
        views = await self.service.resolve_technique_views(telegram_id=101, techniques=submitted)
        self.assertEqual(submitted, before)
        self.assertEqual(views[0]["description"], source)
        self.assertEqual(views[0]["name"], "Лесть")
        self.assertEqual(views[0]["catalog_status"], "found")
        self.assertEqual(views[0]["catalog_entry"]["description"], source)
        self.assertEqual(views[0]["catalog_entry"]["category"], "defense")
        self.assertNotIn("activation_chakra_cost", views[0]["catalog_entry"])
        with self.manager.engine.connect() as connection:
            self.assertEqual(connection.scalar(sa.select(sa.func.count()).select_from(SocialTechnique)), 1)

    async def test_missing_and_ambiguous_matches_discard_untrusted_old_catalog_data(self):
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(SocialTechnique), [{"name": "Лесть"}, {"name": "Лесть"}])
        submitted = [
            {"kind": "social", "name": "Лесть", "catalog_entry": {"description": "Старая версия"}},
            {"kind": "social", "name": "Лес", "catalog_entry": {"description": "Ошибочное совпадение"}},
        ]
        views = await self.service.resolve_technique_views(telegram_id=101, techniques=submitted)
        self.assertEqual([view["catalog_status"] for view in views], ["ambiguous", "missing"])
        self.assertTrue(all("catalog_entry" not in view for view in views))
