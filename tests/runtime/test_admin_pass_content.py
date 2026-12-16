"""Verify that the browser's publication workflow uses the same visibility rules as the bot."""

import asyncio
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.bootstrap.services import create_services
from sw_bot.config import SWAPIConfig
from sw_bot.database import models as db
from sw_bot.interfaces.http.factory import create_app
from sw_bot.interfaces.http.web_session import issue_session
from tests.business.documents import MemoryDocumentStore
from tests.business.storage import SqlManager

BASE = "/app/admin/publications"
SECRET = "publication-workspace-tests"


class AdminPassContentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": SECRET}))
        manager = SqlManager()
        self.addCleanup(manager.engine.dispose)
        with manager.engine.begin() as conn:
            conn.execute(
                sa.insert(db.TelegramUser),
                [
                    {"user_id": 1, "telegram_id": 101, "is_superadmin": True},
                    {"user_id": 2, "telegram_id": 102, "is_superadmin": False},
                ],
            )
        self.services = create_services(manager, documents=MemoryDocumentStore())
        self.app = create_app(SWAPIConfig.get_example())
        self.app.state.runtime = SimpleNamespace(services=self.services)

    async def request(self, suffix="", *, method="GET", body=None, telegram_id=101, expected=200):
        path, _, query = (BASE + suffix).partition("?")
        token = issue_session(telegram_id, SECRET, now=int(time.time()))
        stream = asyncio.Queue()
        stream.put_nowait({"type": "http.request", "body": json.dumps(body).encode() if body else b""})
        messages = []

        async def send(message):
            messages.append(message)

        await self.app(
            {
                "type": "http",
                "asgi": {"version": "3.0", "spec_version": "2.4"},
                "scheme": "https",
                "method": method,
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

    async def test_scheduled_form_with_styles(self):
        fields = dict(
            title="A",
            body="🌿 привет",
            audience="admins",
            kind="exclusive",
            operation_key="b" * 32,
            publish_at="2099-01-01T12:15+03:00",
            entities=[dict(type="bold", offset=5, length=6)],
        )
        result = await self.request(method="POST", body=fields)
        self.assertEqual(result["entities"][0]["offset"], 5)
        self.assertEqual(result["audience"], "admins")
        self.assertTrue(result["publish_at"])
        await self.request(method="POST", body={**fields, "audience": "wrong"}, expected=422)
        await self.request(
            method="POST",
            body={**fields, "entities": [dict(type="text_link", url="javascript:1", offset=2, length=2)]},
            expected=422,
        )

    async def test_publish_preview_data_release_and_withdraw(self):
        fields = {
            "title": "Новое оформление досье",
            "body": "Первые строки\n\nВторой абзац.",
            "kind": "early_access",
            "feature_key": "test_dossier_style",
            "operation_key": "a" * 32,
        }
        await self.request(method="POST", body={**fields, "feature_key": None}, expected=422)
        await self.request(method="POST", body=fields, telegram_id=102, expected=403)
        self.assertEqual({"items": [], "has_next": False}, await self.request())

        post = await self.request(method="POST", body=fields)
        self.assertEqual(post, await self.request(method="POST", body=fields))
        post_route = "/" + post["id"]
        service = self.services.shinobipass.content
        summary = (await self.request())["items"][0]
        self.assertNotIn("body", summary)
        self.assertNotIn("feature_key", summary)
        self.assertEqual(fields["body"], (await self.request(post_route))["body"])
        await self.request(telegram_id=102, expected=403)
        await self.request(post_route, telegram_id=102, expected=403)
        await self.request(post_route + "/release", method="POST", telegram_id=102, expected=403)
        with self.assertRaises(ApplicationValidationError):
            await service.get(telegram_id=102, content_id=int(post["id"]))

        await self.request(post_route + "/release", method="POST", expected=204)
        self.assertTrue((await self.request(post_route))["released_at"])
        self.assertTrue(await service.feature_available(telegram_id=102, feature_key=fields["feature_key"]))
        await self.request(post_route, method="DELETE", telegram_id=102, expected=403)
        await self.request(post_route, method="DELETE", expected=204)
        self.assertFalse(await service.feature_available(telegram_id=102, feature_key=fields["feature_key"]))
        await self.request(post_route, expected=404)

    async def test_paginated_summaries_only_offer_an_existing_page(self):
        service = self.services.shinobipass.content
        for index in range(10):
            await service.publish(
                telegram_id=101, title=f"Материал {index}", body="Текст", kind="exclusive", operation_key=str(index)
            )
        first = await self.request()
        self.assertEqual(10, len(first["items"]))
        self.assertFalse(first["has_next"])
        await service.publish(telegram_id=101, title="Новый пост", body="Текст", kind="exclusive", operation_key="10")
        self.assertTrue((await self.request())["has_next"])
        self.assertEqual(["Материал 0"], [item["title"] for item in (await self.request("?offset=10"))["items"]])
