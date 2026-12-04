"""Technique rank order is applied before catalog limits and pagination."""

import unittest

import sqlalchemy as sa

from sw_bot.database import models as db
from tests.business.test_catalog_administration import CatalogAdministrationFixture


class TechniqueCatalogOrderTests(CatalogAdministrationFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.CombatTechnique),
                [
                    {"combat_technique_id": index, "name": name, "rank": rank}
                    for index, (name, rank) in enumerate(
                        (
                            ("Альфа S", "S"),
                            ("Бета A", "A"),
                            ("Гамма B", "B"),
                            ("Дельта C", "C"),
                            ("Эпсилон D", "D"),
                            ("Яркая E", "E"),
                            ("А неизвестная", None),
                        ),
                        1,
                    )
                ],
            )
            connection.execute(sa.insert(db.SocialTechnique).values(social_technique_id=1, name="Переговоры"))

    async def test_reference_search_sorts_before_limit(self):
        rows = await self.services.catalogs.search_entries(telegram_id=101, kind="combat", limit=3)
        self.assertEqual([row["rank"] for row in rows], ["E", "D", "C"])

    async def test_admin_catalog_sorts_before_pagination(self):
        first = await self.service.search_entries(telegram_id=101, kind="combat", limit=3)
        second = await self.service.search_entries(telegram_id=101, kind="combat", offset=3, limit=3)
        final = await self.service.search_entries(telegram_id=101, kind="combat", offset=6, limit=3)
        self.assertEqual([row["name"] for row in first["entries"]], ["Яркая E", "Эпсилон D", "Дельта C"])
        self.assertEqual([row["name"] for row in second["entries"]], ["Гамма B", "Бета A", "Альфа S"])
        self.assertEqual([row["name"] for row in final["entries"]], ["А неизвестная"])

    async def test_rankless_social_catalog_keeps_its_supported_name_order(self):
        self.assertEqual(
            (await self.services.catalogs.search_entries(telegram_id=101, kind="social"))[0]["name"],
            "Переговоры",
        )
        self.assertEqual(
            (await self.service.search_entries(telegram_id=101, kind="social"))["entries"][0]["name"],
            "Переговоры",
        )


if __name__ == "__main__":
    unittest.main()
