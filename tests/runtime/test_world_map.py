"""Exercise atlas endpoints against real account, character and registration queries."""

import asyncio
import json
import os
import re
import time
import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

import sqlalchemy as sa

from sw_bot.bootstrap.services import create_services
from sw_bot.config import SWAPIConfig
from sw_bot.database import models as db
from sw_bot.interfaces.http.factory import create_app
from sw_bot.interfaces.http.web_session import SESSION_AGE, issue_session
from sw_bot.modules.shinobipass.access import utcnow
from tests.business.documents import MemoryDocumentStore
from tests.business.registration import seed_approved_registration
from tests.business.storage import SqlManager

SECRET = "atlas-test-session"
WORLD = "/app/map/world"
VILLAGE = "/app/map/my-village"


async def request(app, path, token=None):
    """Drive the ASGI application without starting a listener or adding a test dependency."""
    url = urlsplit(path)
    headers = [(b"authorization", f"Bearer {token}".encode())] if token else []
    messages = []
    incoming = asyncio.Queue()
    incoming.put_nowait({"type": "http.request", "body": b"", "more_body": False})

    async def send(message):
        messages.append(message)

    await app(
        {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.4"},
            "scheme": "https",
            "method": "GET",
            "path": url.path,
            "root_path": "",
            "query_string": url.query.encode(),
            "headers": headers,
            "client": ("127.0.0.1", 40000),
            "server": ("127.0.0.1", 443),
        },
        incoming.get,
        send,
    )
    start, *parts = messages
    return start["status"], dict(start["headers"]), b"".join(part["body"] for part in parts)


class MiniAppShellTests(unittest.IsolatedAsyncioTestCase):
    """Keep anonymous page shells and their public dependencies available at stable URLs."""

    async def test_shell_assets_load_with_the_correct_browser_policy(self):
        """Check each page template, its declared assets and Model Viewer policy scope."""
        app = create_app(SWAPIConfig.get_example())
        shells = {
            "/app/admin": False,
            "/app/admin/catalog": False,
            "/app/admin/catalog/import": False,
            "/app/admin/characters/1/model": True,
            "/app/admin/models": True,
            "/app/dossier": False,
            "/app/map": False,
            "/app/player": True,
        }
        asset_urls = set()
        with patch.dict("os.environ", {"WORLD_MAP_ENABLED": "1"}):
            for path, model_viewer in shells.items():
                with self.subTest(path=path):
                    status, headers, body = await request(app, path)
                    self.assertEqual(200, status)
                    self.assertEqual(b"text/html; charset=utf-8", headers[b"content-type"])
                    policy = headers[b"content-security-policy"]
                    self.assertIn(b"frame-ancestors https://web.telegram.org", policy)
                    self.assertEqual(model_viewer, b"'wasm-unsafe-eval'" in policy)
                    asset_urls.update(re.findall(rb"/app/assets/[A-Za-z0-9._-]+", body))

        for path in sorted(asset_urls):
            with self.subTest(asset=path.decode()):
                status, headers, body = await request(app, path.decode())
                self.assertEqual(200, status)
                self.assertEqual(b"nosniff", headers[b"x-content-type-options"])
                self.assertTrue(body)


class WorldMapTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.services = create_services(self.manager, documents=MemoryDocumentStore())
        self.app = create_app(SWAPIConfig.get_example())
        self.app.state.runtime = SimpleNamespace(services=self.services)
        environment = patch.dict(
            "os.environ", {"TELEGRAM_BOT_TOKEN": SECRET, "WORLD_MAP_ENABLED": "1", "WORLD_MAP_3D_ENABLED": "1"}
        )
        environment.start()
        self.addCleanup(environment.stop)
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.TelegramUser),
                [{"user_id": user_id, "telegram_id": 100 + user_id} for user_id in range(1, 8)],
            )
            connection.execute(
                sa.update(db.TelegramUser).where(db.TelegramUser.user_id == 5).values(is_superadmin=True)
            )
            connection.execute(
                sa.update(db.TelegramUser).where(db.TelegramUser.user_id == 7).values(is_questionnaire_reviewer=True)
            )
            connection.execute(
                sa.insert(db.ShinobipassMembership).values(user_id=2, expires_at=utcnow() + timedelta(days=1))
            )
            connection.execute(
                sa.insert(db.Village),
                [
                    {"village_id": 11, "code": "konoha", "name": "Коноха"},
                    {"village_id": 12, "code": "suna", "name": "Суна"},
                    {"village_id": 13, "code": "shiga", "name": "Шига"},
                ],
            )
            seed_approved_registration(connection, owner_user_id=1, village_id=12, reviewer_user_id=5)
            connection.execute(
                sa.insert(db.Character),
                [
                    {"user_id": 2, "name": "Персонаж", "village_id": 11, "status": "active", "is_active": False},
                    {"user_id": 3, "name": "На проверке", "village_id": 12, "status": "pending", "is_active": False},
                    {"user_id": 4, "name": "Из Шиги", "village_id": 13, "status": "active", "is_active": True},
                    {"user_id": 6, "name": "В архиве", "village_id": 11, "status": "archived", "is_active": False},
                ],
            )

    @staticmethod
    def token(telegram_id):
        return issue_session(telegram_id, SECRET, now=int(time.time()))

    async def test_anonymous_world_and_signed_private_village(self):
        status, headers, content = await request(self.app, WORLD)
        self.assertEqual(200, status)
        self.assertEqual(b"private, no-store", headers[b"cache-control"])
        self.assertIsNone(json.loads(content)["myVillageId"])

        expired = issue_session(102, SECRET, now=int(time.time()) - SESSION_AGE - 1)
        forged = self.token(102).replace("102.", "101.", 1)
        for path, token in ((VILLAGE, None), (VILLAGE, expired), (VILLAGE, forged), (WORLD, expired), (WORLD, forged)):
            with self.subTest(path=path):
                status, headers, _ = await request(self.app, path, token)
                self.assertEqual(401, status)
                self.assertEqual(b"private, no-store", headers.get(b"cache-control"))

    async def test_published_konoha_plan_matches_its_parent_terrain(self):
        _, _, public = await request(self.app, WORLD)
        world = json.loads(public)
        marker = next(village for village in world["villages"] if village["id"] == "konoha")
        parent = next(cell for cell in world["cells"] if f"{cell['q']},{cell['r']}" == marker["cell"])
        status, _, interior = await request(self.app, VILLAGE, self.token(102))
        self.assertEqual(200, status)
        plan = json.loads(interior)
        self.assertEqual(19, len(plan["cells"]))
        self.assertEqual(
            {("lowland", "forest", parent["elevation"])},
            {(cell["relief"], cell["biome"], cell["elevation"]) for cell in plan["cells"]},
        )

    async def test_unregistered_unsubscribed_and_pending_accounts_can_only_see_the_public_world(self):
        _, _, public = await request(self.app, WORLD)
        for user in (101, 103, 104, 105, 106, 999):
            with self.subTest(user=user):
                token = self.token(user)
                status, headers, content = await request(self.app, WORLD, token)
                self.assertEqual(200, status)
                self.assertEqual(b"private, no-store", headers[b"cache-control"])
                self.assertEqual(json.loads(public), json.loads(content))
                self.assertEqual(403, (await request(self.app, VILLAGE, token))[0])
        for path in ("/app/player/session", "/app/player/account", "/app/player/requests"):
            self.assertEqual(401, (await request(self.app, path))[0])
            self.assertEqual(403, (await request(self.app, path, self.token(104)))[0])
        self.assertEqual(200, (await request(self.app, "/app/player/session", self.token(105)))[0])

    async def test_direct_village_plan_keeps_resident_and_administrator_scope(self):
        prefix = "/app/map/villages/"
        status, headers, body = await request(self.app, prefix + "11", self.token(102))
        self.assertEqual(200, status)
        self.assertEqual(b"private, no-store", headers[b"cache-control"])
        self.assertEqual("konoha", json.loads(body)["village"]["id"])
        self.assertEqual(403, (await request(self.app, prefix + "12", self.token(102)))[0])
        self.assertEqual(403, (await request(self.app, prefix + "13", self.token(104)))[0])
        self.assertEqual(401, (await request(self.app, prefix + "11"))[0])
        self.assertEqual(200, (await request(self.app, prefix + "12", self.token(105)))[0])
        self.assertEqual(404, (await request(self.app, prefix + "13", self.token(105)))[0])

    async def test_unpublished_village_plan_keeps_private_error_headers(self):
        """Return the user-facing plan error with the same cache policy as a private plan."""
        status, headers, body = await request(self.app, "/app/map/villages/13", self.token(105))
        self.assertEqual(404, status)
        self.assertEqual(b"private, no-store", headers.get(b"cache-control"))
        self.assertEqual(b"nosniff", headers.get(b"x-content-type-options"))
        self.assertIn("пока не опубликован", json.loads(body)["detail"])

    async def test_invalid_village_plan_link_has_recovery_copy(self):
        """Tell users how to recover from a broken village link without rendering field errors."""
        status, headers, body = await request(self.app, "/app/map/villages/0", self.token(105))
        self.assertEqual(422, status)
        self.assertEqual(b"private, no-store", headers.get(b"cache-control"))
        self.assertIn("Открой", json.loads(body)["detail"])

    async def test_questionnaire_role_stays_scoped_and_needs_pass_for_mini_app(self):
        token = self.token(107)
        self.assertEqual(200, (await request(self.app, WORLD, token))[0])
        for path in (
            "/app/player/workspaces",
            "/app/admin/requests",
            "/app/admin/requests/filter-options?kind=village",
            "/app/admin/missions/create-options",
            "/app/admin/catalog/item/fields",
            "/app/admin/models/characters",
            "/app/admin/villages/11/buildings",
            "/app/admin/characters/1/sections/features/edit",
        ):
            with self.subTest(path=path):
                self.assertEqual(403, (await request(self.app, path, token))[0])

        # The bot's reviewer service still works independently of the Mini App pass.
        await self.services.moderation.count_review_queue(telegram_id=107)
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.ShinobipassMembership).values(user_id=7, expires_at=utcnow() + timedelta(days=1))
            )
        status, _, content = await request(self.app, "/app/admin/requests", token)
        self.assertEqual(200, status)
        self.assertEqual({"questionnaires": True, "game": False}, json.loads(content)["request_scope"])

    async def test_world_projects_approved_geometry_without_private_fields(self):
        status, _, content = await request(self.app, WORLD, self.token(102))
        self.assertEqual(200, status)
        world = json.loads(content)
        self.assertEqual({"revision", "hex", "cells", "territories", "villages", "myVillageId", "enable3d"}, set(world))
        self.assertEqual(728, len(world["cells"]))
        self.assertEqual(21, len(world["territories"]))
        self.assertEqual("konoha", world["myVillageId"])
        self.assertEqual(
            {"konoha": "6,10", "iwa": "4,3", "suna": "-5,15", "kumo": "19,3", "kiri": "16,13"},
            {village["id"]: village["cell"] for village in world["villages"]},
        )
        self.assertEqual({"id", "name", "cell", "territoryId", "status"}, set(world["villages"][0]))
        self.assertEqual({"x": 64.65063509461096, "y": 65}, world["hex"]["origin"])
        self.assertEqual(25, world["hex"]["radius"])
        self.assertEqual([3, 0, 0, 0, 0, 2], next(c["rivers"] for c in world["cells"] if (c["q"], c["r"]) == (8, 6)))
        cells = {(cell["q"], cell["r"]): cell for cell in world["cells"]}
        oasis = cells[-2, 13]
        self.assertEqual(
            ("water", "lake", "oasis", "wind"),
            (oasis["surface"], oasis["water"], oasis["feature"], oasis["territoryId"]),
        )
        self.assertEqual("waterfall", cells[13, 11]["feature"])
        self.assertEqual("waterfall", cells[9, 8]["feature"])
        self.assertEqual("lake", cells[9, 9]["water"])
        self.assertEqual(3, cells[0, 13]["rivers"][4])
        self.assertEqual(3, cells[-1, 14]["rivers"][1])
        self.assertTrue(all("notes" not in cell and "building" not in cell for cell in world["cells"]))

    async def test_interior_is_chosen_from_current_character_and_rechecked_after_transfer_and_block(self):
        token = self.token(102)
        status, headers, content = await request(self.app, VILLAGE + "?villageId=suna", token)
        self.assertEqual(200, status)
        self.assertEqual(b"private, no-store", headers[b"cache-control"])
        konoha = json.loads(content)
        self.assertEqual("konoha", konoha["village"]["id"])
        self.assertEqual(19, len(konoha["cells"]))
        self.assertEqual(39, konoha["hex"]["radius"])
        self.assertEqual([], konoha["territories"])
        self.assertEqual("headquarters", next(c["building"] for c in konoha["cells"] if (c["q"], c["r"]) == (0, 0)))
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(db.Character).where(db.Character.user_id == 2).values(village_id=12))
        status, _, content = await request(self.app, VILLAGE, token)
        self.assertEqual(200, status)
        suna = json.loads(content)
        self.assertEqual("suna", suna["village"]["id"])
        self.assertEqual(konoha["revision"], suna["revision"])
        self.assertEqual("ruined", next(c["condition"] for c in suna["cells"] if (c["q"], c["r"]) == (0, 0)))

        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.ShinobipassMembership)
                .where(db.ShinobipassMembership.user_id == 2)
                .values(expires_at=utcnow() - timedelta(seconds=1))
            )
        self.assertEqual(403, (await request(self.app, VILLAGE, token))[0])
        self.assertIsNone(json.loads((await request(self.app, WORLD, token))[2])["myVillageId"])
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.ShinobipassMembership)
                .where(db.ShinobipassMembership.user_id == 2)
                .values(expires_at=utcnow() + timedelta(days=1))
            )
            connection.execute(sa.update(db.TelegramUser).where(db.TelegramUser.user_id == 2).values(is_blocked=True))
        status, _, content = await request(self.app, WORLD, token)
        self.assertEqual(200, status)
        self.assertIsNone(json.loads(content)["myVillageId"])
        self.assertEqual(403, (await request(self.app, VILLAGE, token))[0])

    async def test_disabled_atlas_has_no_shell_or_data_routes(self):
        with patch.dict("os.environ", {"WORLD_MAP_ENABLED": "0"}):
            for path in ("/app/map", WORLD, VILLAGE):
                with self.subTest(path=path):
                    status, headers, _ = await request(self.app, path, self.token(102))
                    self.assertEqual(404, status)
                    self.assertEqual(b"private, no-store", headers.get(b"cache-control"))

    async def test_assets_do_not_serve_private_snapshots(self):
        for path in ("/app/assets/release.json", "/app/assets/suna.json", "/app/map/villages/suna"):
            self.assertEqual(404, (await request(self.app, path, self.token(102)))[0])

    async def test_shell_and_module_load_without_a_session(self):
        with patch.dict("os.environ"):
            os.environ.pop("WORLD_MAP_ENABLED", None)
            status, headers, html = await request(self.app, "/app/map")
        self.assertEqual(200, status)
        self.assertIn(b"frame-ancestors https://web.telegram.org", headers[b"content-security-policy"])
        self.assertIn(b"/app/assets/world-map.js", html)
        self.assertNotIn(b'"cells":', html)
        status, headers, _ = await request(self.app, "/app/assets/world-map.js")
        self.assertEqual(200, status)
        self.assertEqual(b"text/javascript; charset=utf-8", headers[b"content-type"])

    async def test_3d_can_be_disabled_while_an_authorized_player_keeps_the_world(self):
        with patch.dict("os.environ", {"WORLD_MAP_3D_ENABLED": "0"}):
            status, _, content = await request(self.app, WORLD, self.token(102))
        self.assertEqual(200, status)
        self.assertIs(json.loads(content)["enable3d"], False)
