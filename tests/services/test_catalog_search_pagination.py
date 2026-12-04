"""Equipment selection can browse beyond the first catalog page."""

import unittest

import sqlalchemy as sa

from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.modules.catalogs.service import CatalogService
from sw_bot.modules.workflow.service import WorkflowService
from tests.business.storage import SqlManager


class CatalogSearchPaginationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        operations = OperationFactory(self.manager)
        self.catalogs = CatalogService(operations, WorkflowService(operations))
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(db.TelegramUser).values(user_id=1, telegram_id=101))
            connection.execute(
                sa.insert(db.ItemTemplate),
                [{"code": f"paging-{index}", "name": f"Предмет {index:03}"} for index in range(73)],
            )

    async def test_offset_applies_after_filtering_without_truncating_the_catalog(self):
        page = await self.catalogs.search_entries(telegram_id=101, kind="item", offset=60, limit=10)
        self.assertEqual([row["name"] for row in page], [f"Предмет {index:03}" for index in range(60, 70)])
        filtered = await self.catalogs.search_entries(
            telegram_id=101, kind="item", query="Предмет 06", offset=5, limit=10
        )
        self.assertEqual([row["name"] for row in filtered], [f"Предмет {index:03}" for index in range(65, 70)])
