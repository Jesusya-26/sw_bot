"""Verify that each village workspace serves its own building and attachment projection."""

import json
import time
import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import quote

import sqlalchemy as sa

from sw_bot.bootstrap.services import create_services
from sw_bot.config import SWAPIConfig
from sw_bot.database import models as db
from sw_bot.interfaces.http.factory import create_app
from sw_bot.interfaces.http.web_session import issue_session
from sw_bot.modules.shinobipass.access import utcnow
from tests.runtime.test_world_map import request
from tests.services import test_village_content as fixture
from tests.services.test_attachments import PNG, MemoryDocuments

SECRET = "village-wiki-test-session"
WORKSPACE = "/app/player/village/workspace"
SECTIONS = "/app/player/village/sections"
ADMIN = "/app/admin/villages/1/buildings"


class VillageWorkspaceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        fixture.VillageContentTests.setUp(self)
        self.services = create_services(self.manager, documents=MemoryDocuments())
        self.app = create_app(SWAPIConfig.get_example())
        self.app.state.runtime = SimpleNamespace(services=self.services)
        environment = patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": SECRET})
        environment.start()
        self.addCleanup(environment.stop)
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(db.VillageAdmin), [{"user_id": 2, "village_id": 1}])
            connection.execute(
                sa.insert(db.ShinobipassMembership),
                [{"user_id": user_id, "expires_at": utcnow() + timedelta(days=1)} for user_id in (1, 2)],
            )
            connection.execute(
                sa.insert(db.BuildingType),
                [
                    {"building_type_id": 1, "code": "entertainment", "name": "Парк"},
                    {"building_type_id": 2, "code": "operational", "name": "Оперативное"},
                ],
            )
            connection.execute(
                sa.insert(db.VillageBuilding),
                [
                    {
                        "village_building_id": building_id,
                        "building_type_id": building_type,
                        "village_id": village_id,
                        "name": name,
                        "status": status,
                        "description": "Полное описание",
                        "effect": "Эффект",
                        "map_x": 2,
                        "map_y": 3,
                    }
                    for building_id, building_type, village_id, name, status in (
                        (1, 1, 1, "Парк", "active"),
                        (2, 2, 1, "АНБУ", "active"),
                        (3, 1, 1, "Архив", "archived"),
                        (4, 1, 2, "Чужой парк", "active"),
                    )
                ],
            )
            connection.execute(
                sa.insert(db.VillageDocument),
                [
                    {
                        "village_document_id": n,
                        "village_id": 1,
                        "import_key": f"document-{n}",
                        "kind": "document",
                        "title": f"Document {n}",
                        "is_private": private,
                    }
                    for n, private in ((1, False), (2, True))
                ],
            )

    async def get(self, path, telegram_id=102, expected=200):
        token = issue_session(telegram_id, SECRET, now=int(time.time()))
        status, headers, body = await request(self.app, path, token)
        self.assertEqual(expected, status, (path, body))
        return headers, body

    async def json(self, path, telegram_id=102):
        return json.loads((await self.get(path, telegram_id))[1])

    async def test_explicit_player_projection_matches_resident_visibility(self):
        player = await self.json(WORKSPACE + "?view=player")
        self.assertTrue(player["village"]["can_admin"])
        self.assertFalse(player["village"]["administrative"])
        self.assertEqual(["shinobi", "buildings", "documents", "map"], player["sections"])
        self.assertNotIn("budget_ryo", player["village"])
        for path, ids in (
            ("buildings", ["1"]),
            ("documents", ["1"]),
            ("map", ["1"]),
        ):
            expected = await self.json(f"{SECTIONS}/{path}?view=player", 101)
            actual = await self.json(f"{SECTIONS}/{path}?view=player")
            self.assertEqual(ids, [item["id"] for item in actual["items"]])
            self.assertEqual(expected, actual)
        buildings = await self.json(ADMIN + "?view=player")
        self.assertEqual([{"id": "1", "name": "Парк"}], buildings["categories"])
        self.assertEqual([], (await self.json(ADMIN + "?view=player&category=2"))["items"])
        self.assertEqual([], (await self.json(ADMIN + "?view=player&q=" + quote("АНБУ")))["items"])
        for section in ("teams", "organizations", "missions", "treasury", "awareness"):
            await self.get(f"{SECTIONS}/{section}?view=player", expected=403)
        await self.get(f"{SECTIONS}/documents/2?view=player", expected=404)
        for building_id in (2, 3):
            await self.get(f"{ADMIN}/{building_id}?view=player", expected=404)

    async def test_admin_mode_requires_current_role_and_keeps_legacy_projection(self):
        for path in (WORKSPACE, SECTIONS + "/buildings", SECTIONS + "/buildings/1", ADMIN, ADMIN + "/1"):
            await self.get(path + "?view=admin", 101, expected=403)
        self.assertTrue((await self.json(WORKSPACE + "?view=admin"))["village"]["administrative"])
        self.assertTrue((await self.json(WORKSPACE))["village"]["administrative"])
        self.assertEqual(["2", "1"], [item["id"] for item in (await self.json(ADMIN + "?view=admin"))["items"]])
        self.assertEqual(2, (await self.json(ADMIN + "/1?view=admin"))["map_x"])
        await self.get(ADMIN + "/1?view=private", expected=422)
        await self.get(ADMIN.replace("/1/", "/2/") + "?view=player", expected=403)
        foreign = await self.json(ADMIN.replace("/1/", "/2/") + "/4?view=player", 103)
        self.assertEqual("Суна", foreign["village_name"])
        self.assertFalse(foreign["administrative"])
        self.assertTrue(foreign["can_admin"])

    async def test_building_placement_is_only_in_administrative_projection(self):
        """Keep atlas placement metadata out of the building article shown to players."""
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.AtlasBuildingPlacement).values(building_id=1, layer="village", area_id=1, q=1, r=0)
            )
        player_article = SECTIONS + "/buildings/1"
        for path in (ADMIN + "/1", player_article):
            with self.subTest(path=path):
                admin = await self.json(path + "?view=admin")
                self.assertEqual("village", admin["map_placement"]["layer"])
                self.assertEqual("1,0", admin["map_placement"]["cell"])
                public = await self.json(path + "?view=player")
                self.assertNotIn("map_placement", public)
                self.assertNotIn("map_x", public)
                self.assertNotIn("map_y", public)
        resident = await self.json(player_article + "?view=player", 101)
        self.assertNotIn("map_placement", resident)

    async def test_admin_file_gallery_requires_role_and_exact_character(self):
        uploaded = await self.services.attachments.upload(
            telegram_id=103,
            target_kind="character",
            target_id=11,
            content=PNG,
            filename="Портрет.png",
            submission_key="admin-portrait",
        )
        base = "/app/admin/attachments/character/"
        path = base + "11"
        result = await self.json(path + "?kind=image", 103)
        self.assertTrue(result["can_manage"])
        self.assertEqual(["Портрет.png"], [entry["name"] for entry in result["items"]])
        selected = "/" + str(uploaded.attachment_id)
        headers, body = await self.get(path + selected + "?preview=true", 103)
        self.assertTrue(dict(headers)[b"content-type"].startswith(b"image/"))
        self.assertTrue(body)
        await self.get(path + selected, 101, expected=403)
        await self.get(base + "12" + selected, 103, expected=404)

    async def test_building_gallery_serves_only_images_of_the_current_visible_building(self):
        async def upload(building_id, filename, content):
            return await self.services.attachments.upload(
                telegram_id=103,
                target_kind="building",
                target_id=building_id,
                content=content,
                filename=filename,
                submission_key=f"{building_id}-{filename}",
            )

        first = await upload(1, "park.png", PNG)
        second = await upload(1, "entrance.png", PNG)
        file = await upload(1, "notes.txt", b"private notes")
        foreign = await upload(2, "private.png", PNG)
        page = SECTIONS + "/buildings/1"
        detail = await self.json(page + "?view=player", 101)
        self.assertEqual("Коноха", detail["village_name"])
        self.assertEqual("entertainment", detail["building_type_code"])
        self.assertEqual("Полное описание", detail["body"])
        self.assertEqual("Эффект", detail["effect"])
        self.assertFalse(detail["can_admin"])
        self.assertFalse(detail["administrative"])
        self.assertNotIn("map_x", detail)
        self.assertEqual(
            [
                {"name": name, "main": False, "url": f"{page}/images/{image.attachment_id}?view=player"}
                for image, name in ((first, "park.png"), (second, "entrance.png"))
            ],
            detail["images"],
        )
        url = detail["images"][0]["url"]
        headers, body = await self.get(url, 101)
        self.assertEqual(b"private, no-store", headers[b"cache-control"])
        self.assertEqual(b"nosniff", headers[b"x-content-type-options"])
        self.assertTrue(headers[b"content-type"].startswith(b"image/"))
        self.assertNotEqual(PNG, body)
        for attachment in (file, foreign):
            await self.get(f"{ADMIN}/1/images/{attachment.attachment_id}?view=admin", expected=404)
        await self.get(f"{page}/images/{foreign.attachment_id}?view=player", 101, expected=404)
        await self.get(f"{ADMIN}/2/images/{foreign.attachment_id}?view=player", expected=404)
        await self.get(f"{ADMIN}/2/images/{foreign.attachment_id}?view=admin")
        await self.get(f"{ADMIN}/1/images/{first.attachment_id}?view=player", 101, expected=403)
        await self.get(f"{page}/images/{first.attachment_id}?view=admin", 101, expected=403)

        await self.services.attachments.delete(telegram_id=103, attachment_id=second.attachment_id)
        await self.get(detail["images"][1]["url"], 101, expected=404)
        self.assertEqual(detail["images"][:1], (await self.json(page + "?view=player", 101))["images"])

        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(db.Village).where(db.Village.village_id == 1).values(buildings_enabled=False))
        await self.get(url, 101, expected=403)
        await self.get(ADMIN + "/1?view=admin", expected=403)
