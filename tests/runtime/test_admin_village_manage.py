"""Verify native village editing without invoking the Telegram workspace."""

import asyncio
import json
import time
import unittest
from unittest.mock import AsyncMock, patch
from urllib.parse import quote, urlsplit

import sqlalchemy as sa

from sw_bot.database import models as db
from sw_bot.interfaces.http.web_session import issue_session
from tests.runtime import test_village_workspace as fixture
from tests.services.test_attachments import PNG

BASE = "/app/admin/villages/1/manage"


class AdminVillageManageTests(unittest.IsolatedAsyncioTestCase):
    async def test_village_admin_can_approve_own_request_in_mini_app(self):
        created = await self.services.workflow.submit_post(
            telegram_id=102, character_id=12, url="https://example.test/own-admin-post", post_type="solo"
        )
        queue = await self.call(base="/app/admin/requests")
        self.assertIn(str(created.request_id), {row["request_id"] for row in queue["items"]})
        options = {"base": "/app/admin/next", "method": "POST"}
        detail = await self.call(body={"section": "requests", "request_id": str(created.request_id)}, **options)
        approve = next(
            control["action"]
            for card in detail["cards"]
            for row in card["rows"]
            for control in row
            if control.get("intent") == "approve"
        )
        await self.call(body={"view": detail["view"], "action": approve}, **options)
        accepted = await self.services.workflow.get_request(telegram_id=102, request_id=created.request_id)
        self.assertEqual("approved", accepted.status)

    async def test_village_admin_workspace_shows_only_assigned_villages(self):
        options = {"base": "/app/admin/next", "method": "POST"}
        listing = await self.call(body={"section": "villages"}, **options)
        cards = json.dumps(listing["cards"], ensure_ascii=False)
        self.assertIn("Коноха", cards)
        self.assertNotIn("Ива", cards)
        denied = await self.call(body={"section": "villages", "village_id": "3"}, expected=403, **options)
        self.assertEqual("У тебя нет прав на управление этой деревней.", denied["detail"])
        await self.call(body={"section": "villages", "village_id": "1"}, **options)

    def setUp(self):
        fixture.VillageWorkspaceTests.setUp(self)
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(db.Village).values(village_id=3, code="iwa", name="Ива", status="active"))
            connection.execute(
                sa.update(db.Village)
                .where(db.Village.village_id == 1)
                .values(budget_ryo=9_007_199_254_740_993, budget_confirmed_at=sa.func.now())
            )

    async def call(self, suffix="", *, method="GET", body=None, headers=(), telegram=102, expected=200, base=BASE):
        url = urlsplit(base + suffix)
        token = issue_session(telegram, fixture.SECRET, now=int(time.time()))
        if isinstance(body, dict):
            body = json.dumps(body).encode()
            headers = (*headers, (b"content-type", b"application/json"))
        stream = asyncio.Queue()
        stream.put_nowait({"type": "http.request", "body": body or b"", "more_body": False})
        messages = []

        async def send(message):
            messages.append(message)

        await self.app(
            {
                "type": "http",
                "asgi": {"version": "3.0", "spec_version": "2.4"},
                "scheme": "https",
                "method": method,
                "path": url.path,
                "root_path": "",
                "query_string": url.query.encode(),
                "headers": [(b"authorization", ("Bearer " + token).encode()), *headers],
                "client": ("127.0.0.1", 41022),
                "server": ("127.0.0.1", 443),
            },
            stream.get,
            send,
        )
        start, *parts = messages
        data = b"".join(part["body"] for part in parts)
        self.assertEqual(expected, start["status"], (url.path, data))
        if data and dict(start["headers"]).get(b"content-type") == b"application/json":
            return json.loads(data)
        return data

    async def change(self, section, values, entry=None, *, save=True):
        path = "/editor/" + section
        query = "" if entry is None else f"?entry_id={entry}"
        initial = await self.call(path + query)
        data = {
            "values": values,
            "revision": initial["revision"],
            "reason": "Проверка правки",
            "submission_key": "test-edit-" + section,
        }
        preview = await self.call(path + "/preview" + query, method="POST", body=data)
        result = await self.call(path + "/save" + query, method="POST", body=data) if save else None
        return initial, preview, result

    async def test_native_editor_sections_preserve_scope_fields_and_names(self):
        self.assertEqual(
            {
                "profile",
                "shinobi",
                "teams",
                "organizations",
                "documents",
                "missions",
                "map",
                "buildings",
                "treasury",
                "awareness",
                "export",
            },
            set((await self.call())["sections"]),
        )
        for suffix in ("", "/entries/documents", "/editor/profile", "/choices/character", "/buildings/1/files"):
            await self.call(suffix, telegram=101, expected=403)
        await self.call("/editor/buildings?entry_id=4", expected=404)
        self.assertEqual(
            ["3"], [item["id"] for item in (await self.call("/entries/buildings?q=" + quote("Архив")))["items"]]
        )
        self.assertEqual({"id": "3", "name": "Ива", "value": 0}, (await self.call("/entries/awareness"))["items"][0])
        for section in ("shinobi", "map"):
            self.assertTrue((await self.call("/entries/" + section))["items"])
        self.assertIn("items", await self.call("/entries/missions"))
        self.assertEqual(["11", "12"], [item["id"] for item in (await self.call("/choices/character"))["items"]])

    async def test_each_editable_section_can_preview_and_save(self):
        for section, entry, values in (
            ("profile", None, {"leader_name": "Новый руководитель"}),
            ("buildings", 2, {"name": "Штаб", "members": [{"character_id": "11", "role": "Дозорный"}]}),
            ("teams", None, {"name": "Команда А", "members": [{"character_id": "12", "role": "Командир"}]}),
            ("organizations", None, {"title": "Собрание", "is_private": True, "members": []}),
            ("documents", 2, {"body": "Внутренний документ", "title": "Устав"}),
            ("awareness", 3, {"value": 6}),
            ("treasury", None, {"amount_ryo": "-99"}),
        ):
            with self.subTest(section=section):
                initial, preview, saved = await self.change(section, values, entry)
                self.assertEqual(initial["revision"], preview["revision"])
                self.assertNotEqual(initial["revision"], saved["revision"])
                if section == "treasury":
                    self.assertEqual("9007199254740993", preview["before"]["budget_ryo"])
                    self.assertEqual("9007199254740894", preview["after"]["budget_ryo"])
                    self.assertEqual("-99", (await self.call("/entries/treasury"))["items"][0]["amount_ryo"])
                else:
                    self.assertEqual(values, {key: saved["values"][key] for key in values})
                if "members" in values and values["members"]:
                    self.assertIn(values["members"][0]["character_id"], saved["member_names"])

    async def test_conflicts_kept_separate_from_preview_and_duplicate_retry(self):
        path = "/editor/documents"
        stale = await self.call(path + "?entry_id=2")
        await self.change("documents", {"title": "Новая редакция"}, 2)
        await self.call(
            path + "/save?entry_id=2",
            method="POST",
            expected=409,
            body={
                "values": {"title": "Старая редакция"},
                "revision": stale["revision"],
                "reason": "Проверка конфликта",
                "submission_key": "stale-document",
            },
        )
        self.assertEqual("Новая редакция", (await self.call(path + "?entry_id=2"))["values"]["title"])
        initial = await self.call(path + "?entry_id=1")
        command = {
            "values": {"delete": True},
            "revision": initial["revision"],
            "reason": "Устарело",
            "submission_key": "delete-doc",
        }
        await self.call(path + "/preview?entry_id=1", method="POST", body=command)
        self.assertEqual(initial, await self.call(path + "?entry_id=1"))
        self.assertEqual(
            {"delete": True}, (await self.call(path + "/save?entry_id=1", method="POST", body=command))["values"]
        )
        self.assertEqual(
            {"delete": True}, (await self.call(path + "/save?entry_id=1", method="POST", body=command))["values"]
        )
        await self.call(path + "?entry_id=1", expected=404)

    async def test_building_files_and_village_export_keep_the_original_scope(self):
        endpoint = "/buildings/1/files"
        file = await self.call(
            endpoint,
            method="POST",
            expected=201,
            body=PNG,
            headers=((b"x-attachment-name", b"building.png"), (b"x-submission-key", b"upload-building-image")),
        )
        attachment = endpoint + "/" + file["id"]
        self.assertEqual(PNG, await self.call(attachment))
        await self.call("/buildings/2/files/" + file["id"], expected=404)
        self.assertEqual("image", (await self.call(endpoint))["items"][0]["kind"])
        await self.call(attachment, method="DELETE", expected=204)
        self.assertEqual([], (await self.call(endpoint))["items"])
        with patch("sw_bot.interfaces.http.admin_village_manage.deliver_dossier_document", AsyncMock()) as deliver:
            await self.call("/export/json", method="POST", expected=204)
            self.assertEqual(102, deliver.await_args.args[0])
            self.assertEqual("Коноха.json", deliver.await_args.args[2])
