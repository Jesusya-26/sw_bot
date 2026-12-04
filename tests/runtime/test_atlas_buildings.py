"""Verify atlas placements and private marker visibility against persisted villages."""

import asyncio
import json
import unittest
from urllib.parse import urlsplit

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.database import models as db
from tests.runtime import test_world_map as fixture


class AtlasBuildingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        fixture.WorldMapTests.setUp(self)
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.Village).values(village_id=14, code="iwa", name="Ива", buildings_enabled=True)
            )
            connection.execute(sa.update(db.Village).where(db.Village.village_id == 11).values(buildings_enabled=True))
            connection.execute(sa.insert(db.VillageAdmin).values(user_id=3, village_id=11))
            connection.execute(
                sa.insert(db.Character).values(user_id=7, name="Житель Ивы", village_id=14, status="active")
            )
            connection.execute(
                sa.insert(db.BuildingType),
                [
                    {"building_type_id": 1, "code": "entertainment", "name": "Парк"},
                    {"building_type_id": 2, "code": "defense", "name": "Стена"},
                ],
            )
            connection.execute(
                sa.insert(db.VillageBuilding),
                [
                    {
                        "village_building_id": building_id,
                        "village_id": village,
                        "building_type_id": kind,
                        "status": "active",
                        "name": name,
                        "map_x": legacy[0],
                        "map_y": legacy[1],
                    }
                    for building_id, village, kind, name, legacy in [
                        (1, 11, 1, "Сад", (None, None)),
                        (2, 11, 2, "Стена", (None, None)),
                        (3, 14, 2, "Каменная стена", (None, None)),
                        (4, 11, 1, "Старый парк", (4, 5)),
                    ]
                ],
            )
        self.buildings = self.services.world_map.buildings

    async def get(self, suffix, telegram=None, expected=200):
        token = fixture.WorldMapTests.token(telegram) if telegram else None
        status, headers, body = await fixture.request(self.app, "/app/map" + suffix, token)
        self.assertEqual(expected, status, body)
        self.assertEqual(b"private, no-store", headers[b"cache-control"])
        return json.loads(body) if body else None

    async def put(self, suffix, data, telegram, expected):
        token = fixture.WorldMapTests.token(telegram)
        parsed = urlsplit("/app/map" + suffix)
        incoming, messages = asyncio.Queue(), []
        incoming.put_nowait({"type": "http.request", "body": json.dumps(data).encode(), "more_body": False})

        async def send(message):
            messages.append(message)

        await self.app(
            {
                "type": "http",
                "asgi": {"version": "3.0", "spec_version": "2.4"},
                "scheme": "https",
                "method": "PUT",
                "path": parsed.path,
                "root_path": "",
                "query_string": parsed.query.encode(),
                "headers": [(b"authorization", ("Bearer " + token).encode())],
                "client": ("127.0.0.1", 41022),
                "server": ("127.0.0.1", 443),
            },
            incoming.get,
            send,
        )
        self.assertEqual(expected, messages[0]["status"], messages[1:])

    async def test_roles_filter_markers_separately_from_public_atlas(self):
        fire = {"layer": "world", "cell": "8,5"}
        interior = {"layer": "village", "cell": "1,0"}
        await self.put("/buildings/1/placement", fire, 103, 204)
        await self.put("/buildings/2/placement", interior, 103, 204)
        await self.put("/buildings/3/placement", interior, 105, 204)
        self.assertEqual([], (await self.get("/buildings"))["items"])
        world = await self.get("/world")
        self.assertNotIn("Старый парк", str(world))
        self.assertNotIn("Каменная стена", str(world))
        for telegram, expected in ((102, {"1", "4"}), (103, {"1", "2", "4"}), (105, {"1", "2", "3", "4"})):
            self.assertEqual(expected, {row["id"] for row in (await self.get("/buildings", telegram))["items"]})
        await self.put("/buildings/2/visibility", {"villageIds": ["11", "14"]}, 103, 200)
        self.assertEqual({"1", "2", "4"}, {row["id"] for row in (await self.get("/buildings", 102))["items"]})
        self.assertEqual({"2"}, {row["id"] for row in (await self.get("/buildings", 107))["items"]})
        opened = await self.get("/villages/11", 107)
        self.assertEqual("konoha", opened["village"]["id"])
        await self.put("/buildings/2/visibility", {"villageIds": []}, 103, 200)
        self.assertEqual([], (await self.get("/buildings", 107))["items"])
        await self.get("/villages/11", 107, expected=403)

    async def test_country_scope_and_cell_occupancy_are_rechecked_on_write(self):
        fire = {"layer": "world", "cell": "8,5"}
        place = "/buildings/1/placement"
        await self.put(place, fire, 102, 403)
        await self.put("/buildings/3/placement", fire, 103, 403)
        await self.put("/buildings/3/placement", fire, 105, 400)
        await self.get("/buildings/options?layer=world&cell=4,3", 103, expected=403)
        available = await self.get("/buildings/options?layer=world&cell=8,5", 103)
        self.assertEqual({"1", "2"}, {item["id"] for item in available["items"]})
        await self.put(place, fire, 103, 204)
        await self.put(place, fire, 103, 204)
        await self.put("/buildings/2/placement", fire, 103, 409)
        await self.put("/buildings/2/placement", {"layer": "village", "cell": "-1,0"}, 103, 409)
        await self.put("/buildings/2/placement", {"layer": "village", "cell": "0,0"}, 103, 400)
        await self.put(place, {"layer": None, "cell": None, "expected": {"layer": "village", "cell": "1,0"}}, 103, 409)
        await self.put(place, {"layer": None, "cell": None, "expected": fire}, 103, 204)
        available = await self.get("/buildings/options?layer=world&cell=8,5", 103)
        self.assertIsNone(available["building"])

    async def test_editor_can_save_location_and_fields_atomically(self):
        scope = {"telegram_id": 103, "village_id": 11, "section": "buildings"}
        editor = self.services.village_admin
        new = await editor.get_editor(**scope)
        location = {"layer": "world", "cell": "8,5"}
        values = {"name": "Дозорная башня", "building_type_id": 2, "map_placement": location}
        preview = await editor.preview_change(**scope, values=values, expected_revision=new["revision"])
        self.assertEqual(location, preview["changes"]["map_placement"]["after"])
        self.assertEqual(
            {"1", "2"},
            {item["id"] for item in (await self.get("/buildings/options?layer=world&cell=8,5", 103))["items"]},
        )
        created = await editor.save_change(
            **scope,
            values=values,
            expected_revision=new["revision"],
            submission_key="new-atlas-building",
        )
        self.assertEqual(location, created["values"]["map_placement"])
        item = await self.services.world_map.article_location(
            telegram_id=103, village_id=11, building_id=created["entry_id"]
        )
        self.assertEqual({**location, "territoryId": "fire"}, item)
        patched = dict(scope, entry_id=created["entry_id"])
        await self.buildings.placement(telegram_id=103, building_id=created["entry_id"], location=None)
        with self.assertRaises(ConflictError):
            await editor.save_change(
                **patched,
                values={"description": "Устаревшая форма"},
                expected_revision=created["revision"],
                submission_key="stale-atlas-building",
            )
        with self.assertRaises(ApplicationValidationError):
            await editor.save_change(
                **scope,
                values={**values, "name": "Чужая клетка", "map_placement": {"layer": "world", "cell": "4,3"}},
                expected_revision=(await editor.get_editor(**scope))["revision"],
                submission_key="foreign-atlas-building",
            )
        with self.manager.engine.begin() as connection:
            self.assertIsNone(
                connection.execute(
                    sa.select(db.VillageBuilding.name).where(db.VillageBuilding.name == "Чужая клетка")
                ).scalar_one_or_none()
            )
