"""Exercise exact, revision-bound publication of catalog import batches."""

import json
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException, Response
from starlette.requests import Request

from sw_bot.interfaces.http import admin_catalog_import as batch


class AdminCatalogImportTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.service = SimpleNamespace(
            preview_batch=AsyncMock(), get_batch=AsyncMock(), apply_batch=AsyncMock(), choose_batch_entry=AsyncMock()
        )
        self.app = SimpleNamespace(
            state=SimpleNamespace(runtime=SimpleNamespace(services=SimpleNamespace(catalog_admin=self.service)))
        )
        settings = patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": "fake-test-key"})
        settings.start()
        self.addCleanup(settings.stop)

    def request(self, body: str):
        async def receive():
            return {"type": "http.request", "body": body.encode(), "more_body": False}

        return Request({"type": "http", "headers": [], "app": self.app}, receive)

    async def test_empty_utf8_bom_source_is_rejected_before_staging(self):
        with self.assertRaises(HTTPException) as error:
            await batch.preview(self.request('{"kind":"item","source_text":"\\ufeff  "}'), 44, Response())
        self.assertEqual(error.exception.status_code, 422)
        self.service.preview_batch.assert_not_awaited()

    async def test_only_current_reviewed_plan_can_be_applied(self):
        staged = view(2)
        self.service.preview_batch.return_value = staged
        response = await batch.preview(self.request('{"kind":"item","source_text":"[{}]"}'), 44, Response())
        self.service.apply_batch.assert_not_awaited()
        proof = response["confirmation"]
        self.assertEqual(proof["version"], 2)
        body = json.dumps(proof)
        self.service.get_batch.return_value = view(3)
        with self.assertRaises(HTTPException) as error:
            await batch.apply(self.request(body), 44, 17, Response())
        self.assertEqual(error.exception.status_code, 409)
        self.service.apply_batch.assert_not_awaited()
        self.service.get_batch.return_value = staged
        with self.assertRaises(HTTPException) as error:
            await batch.apply(self.request(body), 45, 17, Response())
        self.assertEqual(error.exception.status_code, 409)
        staged["entries"][0]["name"] = "Изменённая запись"
        with self.assertRaises(HTTPException) as error:
            await batch.apply(self.request(body), 44, 17, Response())
        self.assertEqual(error.exception.status_code, 409)
        self.service.apply_batch.assert_not_awaited()
        staged["entries"][0]["name"] = "Кунай"
        self.service.apply_batch.return_value = {"created": 1, "updated": 0, "skipped": 0, "entries": []}
        result = await batch.apply(self.request(body), 44, 17, Response())
        self.assertEqual(result["created"], 1)
        self.service.apply_batch.assert_awaited_once_with(telegram_id=44, batch_id=17, expected_version=2)

    async def test_ambiguous_row_lists_candidates_without_a_confirmation(self):
        staged = view(3, operation="conflict")
        self.service.preview_batch.return_value = staged
        response = await batch.preview(self.request('{"kind":"item","source_text":"[{}]"}'), 44, Response())
        self.assertIsNone(response["confirmation"])
        self.assertEqual(response["entries"][0]["candidates"], [{"name": "Кунай", "id": "30"}])
        self.service.get_batch.return_value = staged
        with self.assertRaises(HTTPException) as error:
            await batch.decide(
                self.request('{"version":3,"operation":"update","entry_id":"31"}'), 44, 17, 0, Response()
            )
        self.assertEqual(error.exception.status_code, 422)
        self.service.choose_batch_entry.assert_not_awaited()


def view(version, operation="create"):
    entry = {
        "kind": "item",
        "operation": operation,
        "entry_id": None,
        "index": 0,
        "name": "Кунай",
        "issues": [],
        "source_record": {"name": "Кунай"},
        "changes": [],
        "candidates": [{"entry_id": 30, "name": "Кунай"}],
    }
    return {
        "batch_id": 17,
        "version": version,
        "source_name": "Текст",
        "entries": [entry],
        "summary": {operation: 1},
        "can_apply": operation != "conflict",
        "is_applied": False,
        "result": None,
    }
