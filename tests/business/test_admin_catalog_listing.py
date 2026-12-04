"""Keep the native catalog page bounded and its filters stable."""

import unittest

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.database import models as db
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business.test_catalog_administration import CatalogAdministrationFixture


class AdminCatalogListingTests(CatalogAdministrationFixture, unittest.IsolatedAsyncioTestCase):
    """Use real catalog rows, including Cyrillic search and filters."""

    def setUp(self):
        super().setUp()
        with self.manager.engine.begin() as connection:
            for name, rank, classification in [
                ("Ёж 100% Снаряжение", "A", "attack"),
                ("Еж 100X Снаряжение", "E", "attack"),
                ("Туман", "A", "support"),
                ("Шквал", "E", "attack"),
                ("Без ранга", None, None),
            ]:
                connection.execute(
                    sa.insert(db.CombatTechnique).values(name=name, rank=rank, technique_type=classification)
                )
            connection.execute(sa.insert(db.SocialTechnique).values(name="Лесть", category="defense"))
            connection.execute(sa.insert(db.SocialTechnique).values(name="Внушение", category="attack"))

    async def test_sql_page_keeps_rank_order_and_returns_simple_attributes(self):
        first = await self.service.list_entries(telegram_id=101, kind="combat", limit=2)
        second = await self.service.list_entries(telegram_id=101, kind="combat", limit=2, offset=2)
        self.assertEqual(["Еж 100X Снаряжение", "Шквал"], [row["name"] for row in first["entries"]])
        self.assertEqual(["Ёж 100% Снаряжение", "Туман"], [row["name"] for row in second["entries"]])
        self.assertTrue(first["has_more"])
        self.assertEqual({"rank": "E", "technique_type": "attack"}, first["entries"][0]["attributes"])

    async def test_search_uses_unicode_normalization_and_literal_wildcards(self):
        result = await self.service.list_entries(telegram_id=101, kind="combat", query="  еЖ   100% ")
        self.assertEqual(["Ёж 100% Снаряжение"], [row["name"] for row in result["entries"]])

    async def test_filters_and_sort_preserve_role_boundary(self):
        result = await self.service.list_entries(
            telegram_id=101,
            kind="combat",
            sort="name-desc",
            filters={"rank": "E", "classification": "attack"},
        )
        self.assertEqual(["Шквал", "Еж 100X Снаряжение"], [row["name"] for row in result["entries"]])
        result = await self.service.list_entries(telegram_id=101, kind="social", filters={"classification": "defense"})
        self.assertEqual(["Лесть"], [row["name"] for row in result["entries"]])
        with self.assertRaises(AccessDeniedError):
            await self.service.list_entries(telegram_id=102, kind="combat", filters={"rank": "S"})
        with self.assertRaises(ApplicationValidationError):
            await self.service.list_entries(telegram_id=101, kind="social", filters={"rank": "A"})
