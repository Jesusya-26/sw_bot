"""Verify that character roster filters preserve scope and paginate matching rows."""

import unittest

import sqlalchemy as sa

from sw_bot.database import models as db
from tests.runtime import test_admin_village_manage as api_fixture
from tests.runtime import test_village_workspace as village_fixture

BASE = "/app/admin/characters/directory"


class AdminCharacterDirectoryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        village_fixture.VillageWorkspaceTests.setUp(self)
        with self.manager.engine.begin() as conn:
            conn.execute(sa.insert(db.Rank).values(rank_id=1, code="chunin", name="Чунин", sort_order=1))
            conn.execute(sa.insert(db.Clan).values(clan_id=1, village_id=1, name="Хаяси"))
            conn.execute(
                sa.insert(db.ShinobiClass),
                [{"class_id": i, "code": f"class-{i}", "name": label} for i, label in [(1, "Медик"), (2, "Разведчик")]],
            )
            conn.execute(
                sa.insert(db.TelegramUser),
                [{"user_id": i, "telegram_id": i + 100} for i in range(5, 24)],
            )
            conn.execute(
                sa.insert(db.Character),
                [
                    {
                        "character_id": 20 + i,
                        "user_id": i,
                        "name": f"Roster {i}",
                        "village_id": 2 if i == 22 else 1,
                        "status": "active",
                        "clan_id": None if i == 22 else 1,
                        "rank_id": 1,
                    }
                    for i in range(3, 24)
                    if i != 4
                ],
            )
            conn.execute(
                sa.insert(db.CharacterClass),
                [
                    {"character_class_id": 1, "character_id": 23, "class_id": 2, "is_active": True},
                    {"character_class_id": 2, "character_id": 43, "class_id": 1, "is_active": True},
                    {"character_class_id": 3, "character_id": 43, "class_id": 1, "is_active": True},
                    {"character_class_id": 4, "character_id": 41, "class_id": 1, "is_active": False},
                ],
            )

    async def call(self, suffix="", **kwargs):
        return await api_fixture.AdminVillageManageTests.call(self, suffix, base=BASE, **kwargs)

    async def test_filters_apply_before_pagination_and_allow_combined_search(self):
        first = await self.call("?q=Roster&village_id=1&rank_id=1")
        self.assertEqual(15, len(first["items"]))
        second = await self.call("?q=Roster&village_id=1&rank_id=1&cursor=" + first["next_cursor"])
        self.assertEqual(4, len(second["items"]))
        self.assertIsNone(second["next_cursor"])
        result = await self.call("?q=Roster&village_id=1&rank_id=1&clan_id=1&class_id=1")
        self.assertEqual(["Roster 23"], [item["name"] for item in result["items"]])
        self.assertEqual("Коноха", result["items"][0]["village"])
        self.assertEqual("Чунин", result["items"][0]["rank"])
        self.assertEqual(["Archived"], [item["name"] for item in (await self.call("?archived=true"))["items"]])
        self.assertEqual([], (await self.call("?q=%25"))["items"])

    async def test_scope_applies_to_results_and_options(self):
        await self.call("?class_id=1", telegram=101, expected=403)
        scoped = await self.call("?q=Roster")
        protected = next(item for item in scoped["items"] if item["name"] == "Roster 3")
        self.assertFalse(protected["can_open_dossier"])
        self.assertEqual([], (await self.call("?class_id=2"))["items"])
        self.assertEqual([], (await self.call("?village_id=2"))["items"])
        self.assertEqual([{"id": "1", "name": "Коноха"}], scoped["choices"]["village_id"])
        self.assertEqual([{"id": "1", "name": "Медик"}], scoped["choices"]["class_id"])
        full = await self.call("?class_id=2", telegram=103)
        self.assertEqual(["Roster 3"], [item["name"] for item in full["items"]])
        self.assertTrue(full["items"][0]["can_open_dossier"])
