"""Verify that the native account workspace preserves authorization and audited changes."""

import asyncio
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import quote
from uuid import uuid4

import sqlalchemy as sa

from sw_bot.bootstrap.services import create_services
from sw_bot.config import SWAPIConfig
from sw_bot.database import models as db
from sw_bot.interfaces.http.factory import create_app
from sw_bot.interfaces.http.web_session import issue_session
from tests.business.documents import MemoryDocumentStore
from tests.business.storage import SqlManager

BASE = "/app/admin/api/users"
SECRET = "account-workspace-tests"


class AdminUsersTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": SECRET}))
        manager = SqlManager()
        self.addCleanup(manager.engine.dispose)
        with manager.engine.begin() as conn:
            conn.execute(
                sa.insert(db.TelegramUser),
                [
                    {
                        "user_id": n,
                        "telegram_id": 100 + n,
                        "is_superadmin": n == 1,
                        "username": "review_target" if n == 2 else f"user{n}",
                        "first_name": "Александра" if n == 2 else f"Игрок {n}",
                        "last_name": "Тестова" if n == 2 else None,
                    }
                    for n in range(1, 23)
                ],
            )
            conn.execute(sa.insert(db.Village).values(village_id=1, code="konoha", name="Коноха"))
            conn.execute(sa.insert(db.Village).values(village_id=2, code="iwa", name="Ива"))
            conn.execute(sa.insert(db.VillageAdmin).values(user_id=3, village_id=1))
            conn.execute(sa.insert(db.VillageAdmin).values(user_id=3, village_id=2))
        self.manager = manager
        self.services = create_services(manager, documents=MemoryDocumentStore())
        self.app = create_app(SWAPIConfig.get_example())
        self.app.state.runtime = SimpleNamespace(services=self.services)

    async def request(self, suffix="", *, change=None, telegram_id=101, expected=200):
        path, _, query = (BASE + suffix).partition("?")
        token = issue_session(telegram_id, SECRET, now=int(time.time()))
        stream = asyncio.Queue()
        content = json.dumps(change).encode() if change is not None else b""
        stream.put_nowait({"type": "http.request", "body": content})
        messages = []

        async def send(message):
            messages.append(message)

        await self.app(
            {
                "type": "http",
                "asgi": {"version": "3.0", "spec_version": "2.4"},
                "scheme": "https",
                "method": "PATCH" if change is not None else "GET",
                "path": path,
                "root_path": "",
                "query_string": query.encode(),
                "headers": [(b"authorization", ("Bearer " + token).encode()), (b"content-type", b"application/json")],
                "client": ("127.0.0.1", 41022),
                "server": ("127.0.0.1", 443),
            },
            stream.get,
            send,
        )
        start, *parts = messages
        data = b"".join(part["body"] for part in parts)
        self.assertEqual(expected, start["status"], data)
        return json.loads(data) if data else None

    async def test_directory_search_paginates_and_has_named_roles(self):
        first = await self.request()
        self.assertEqual(20, len(first["items"]))
        self.assertEqual("20", first["next_cursor"])
        self.assertTrue(first["items"][2]["village_admin"])
        self.assertEqual(["Ива", "Коноха"], first["items"][2]["village_names"])
        self.assertNotIn("telegram_id", first["items"][1])
        more = await self.request("?cursor=" + first["next_cursor"])
        self.assertEqual(["21", "22"], [item["id"] for item in more["items"]])
        self.assertIsNone(more["next_cursor"])
        result = await self.request("?q=%40REVIEW_TARGET")
        self.assertEqual(["Александра Тестова"], [item["name"] for item in result["items"]])
        self.assertEqual(result, await self.request("?q=" + quote("Александра Тестова")))
        self.assertEqual([], (await self.request("?q=%25"))["items"])

    async def test_detail_applies_and_removes_account_permissions(self):
        await self.request("/2", change={"kind": "reviewer", "enabled": True}, expected=204)
        await self.request("/2", change={"kind": "village", "village_id": "1", "enabled": True}, expected=204)
        detail = await self.request("/2")
        self.assertTrue(detail["user"]["reviewer"])
        self.assertEqual([{"id": "1", "name": "Коноха"}], detail["assigned_villages"])
        self.assertEqual(["Коноха"], detail["user"]["village_names"])
        self.assertEqual("administrator", detail["membership"]["source"])
        await self.request("/2", change={"kind": "block", "enabled": True}, expected=204)
        self.assertTrue((await self.request("/2"))["user"]["blocked"])
        await self.request("/2", change={"kind": "block", "enabled": False}, expected=204)
        await self.request("/2", change={"kind": "reviewer", "enabled": False}, expected=204)
        await self.request("/2", change={"kind": "village", "village_id": "1", "enabled": False}, expected=204)
        detail = await self.request("/2")
        self.assertFalse(detail["user"]["blocked"])
        self.assertFalse(detail["user"]["reviewer"])
        self.assertEqual([], detail["assigned_villages"])
        self.assertFalse(detail["membership"]["active"])

    async def test_directory_filters_roles_villages_status_and_pass_before_pagination(self):
        with self.manager.engine.begin() as conn:
            conn.execute(
                sa.insert(db.Character).values(character_id=1, user_id=22, village_id=2, name="Житель", status="active")
            )
            conn.execute(sa.update(db.TelegramUser).where(db.TelegramUser.user_id == 21).values(is_blocked=True))
        await self.request("/22", change={"kind": "reviewer", "enabled": True}, expected=204)
        await self.request(
            "/22",
            change={"kind": "grant-pass", "days": 7, "reason": "Тест", "operation_key": str(uuid4())},
            expected=204,
        )
        for filters, expected in (
            ("role=village_admin&village_id=2&membership=active", ["3"]),
            ("role=superadmin", ["1"]),
            ("status=blocked&membership=inactive", ["21"]),
            ("role=reviewer&village_id=2&membership=active&status=active&q=user", ["22"]),
            ("role=player&village_id=2", []),
        ):
            with self.subTest(filters=filters):
                result = await self.request("?" + filters)
                self.assertEqual(expected, [item["id"] for item in result["items"]])
                self.assertIsNone(result["next_cursor"])
        await self.request("?role=reviewer&village_id=2", telegram_id=103, expected=403)

    async def test_pass_changes_are_audited_and_retries_do_not_extend_twice(self):
        grant = {"kind": "grant-pass", "days": 30, "reason": "Выдано вручную", "operation_key": str(uuid4())}
        await self.request("/2", change=grant, expected=204)
        before = (await self.request("/2"))["membership"]
        self.assertTrue(before["active"])
        await self.request("/2", change=grant, expected=204)
        self.assertEqual(before, (await self.request("/2"))["membership"])
        await self.request(
            "/2", change={"kind": "revoke-pass", "reason": "Отмена", "operation_key": str(uuid4())}, expected=204
        )
        self.assertFalse((await self.request("/2"))["membership"]["active"])

    async def test_only_superadmin_can_access_accounts_and_submit_changes(self):
        await self.request(telegram_id=103, expected=403)
        await self.request("/2", telegram_id=103, expected=403)
        await self.request("/2", change={"kind": "block", "enabled": True}, telegram_id=103, expected=403)
        await self.request("/1", change={"kind": "block", "enabled": True}, expected=400)
        await self.request("/2", change={"kind": "reviewer", "enabled": "true"}, expected=422)
        self.assertFalse((await self.request("/2"))["user"]["blocked"])
