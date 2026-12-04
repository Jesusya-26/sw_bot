"""Verify that native class and element proposals remain in the scoped moderation queue."""

import unittest

import sqlalchemy as sa

from sw_bot.database import models as db
from tests.runtime import test_admin_village_manage as api_fixture
from tests.runtime import test_village_workspace as village_fixture

BASE = "/app/admin/characters/11/development"


class AdminCharacterDevelopmentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        village_fixture.VillageWorkspaceTests.setUp(self)
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(db.ShinobiClass).values(class_id=1, code="medic", name="Медик"))
            connection.execute(
                sa.insert(db.CharacterClass),
                [{"character_id": 11, "class_id": 1, "character_class_id": number} for number in (13, 14)],
            )
            connection.execute(
                sa.insert(db.Element),
                [
                    {"element_id": 1, "name": "Катон", "kind": "basic_element", "code": "fire"},
                    {"element_id": 2, "name": "Футон", "kind": "basic_element", "code": "wind"},
                ],
            )
            connection.execute(sa.insert(db.CharacterElement).values(character_id=11, element_id=1))

    async def call(self, suffix="", **kwargs):
        return await api_fixture.AdminVillageManageTests.call(self, suffix, base=BASE, **kwargs)

    async def test_native_development_requires_current_administration_even_for_owner(self):
        url = "?kind=class&action=remove"
        await self.call(url, telegram=101, expected=403)
        choices = await self.call(url)
        self.assertEqual(["Приобретение 1", "Приобретение 2"], [item["detail"] for item in choices["items"]])
        self.assertEqual(["13", "14"], [item["acquisition_id"] for item in choices["items"]])
        results = await self.call("?kind=element&action=add")
        self.assertEqual(
            {"Катон": True, "Футон": False}, {item["name"]: item["unavailable"] for item in results["items"]}
        )

    async def test_grants_and_revocations_are_previewed_and_only_submitted_for_review(self):
        for kind, action, catalog, acquisition in (
            ("class", "add", "1", None),
            ("class", "remove", "1", "13"),
            ("element", "add", "2", None),
            ("element", "remove", "1", None),
        ):
            with self.subTest(kind=kind, action=action):
                data = {
                    "character_id": "11",
                    "kind": kind,
                    "action": action,
                    "catalog_id": catalog,
                    "acquisition_id": acquisition,
                    "reason": "Проверка правки",
                    "basis_url": "https://example.test/roleplay",
                    "submission_key": kind + "-" + action,
                }
                await self.call("/preview", method="POST", body=data, telegram=101, expected=403)
                preview = await self.call("/preview", method="POST", body=data)
                reviewed = {**data, **preview}
                await self.call("/submit", method="POST", body=reviewed, telegram=101, expected=403)
                created = (await self.call("/submit", method="POST", body=reviewed))["request"]
                self.assertEqual("pending", created["status"])
                self.assertEqual(created, (await self.call("/submit", method="POST", body=reviewed))["request"])
                await self.call("/submit", method="POST", body={**reviewed, "reason": "Другие данные"}, expected=409)
        with self.manager.engine.connect() as connection:
            self.assertEqual(4, connection.scalar(sa.select(sa.func.count()).select_from(db.Request)))
            self.assertEqual([13, 14], list(connection.scalars(sa.select(db.CharacterClass.character_class_id))))
            self.assertEqual([1], list(connection.scalars(sa.select(db.CharacterElement.element_id))))
