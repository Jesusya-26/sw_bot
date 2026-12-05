"""The player Mini App rechecks SHINOBIPASS after Telegram authenticates an account."""

import json
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
from urllib.parse import unquote

from fastapi import FastAPI

from sw_bot.application.errors import CharacterNotFoundError
from sw_bot.interfaces.documents.dossier import DossierExportRenderer
from sw_bot.interfaces.http.player_access import PlayerIdentity, router
from sw_bot.interfaces.http.player_dossier import router as dossier_router
from sw_bot.interfaces.http.web_session import issue_session
from sw_bot.modules.characters.exports import DossierExportService
from sw_bot.modules.characters.queries import DossierView
from sw_bot.modules.shinobipass.contracts import MembershipStatus
from tests.business.test_dossier_exports import ExportMemoryCache


async def _get(app, path, authorization=None):
    """Drive the real ASGI router without a third-party HTTP test client."""
    path, _, query = path.partition("?")
    send = AsyncMock()
    receive = AsyncMock(return_value={"type": "http.request", "body": b"", "more_body": False})
    await app(
        {
            "type": "http",
            "scheme": "http",
            "method": "GET",
            "path": path,
            "root_path": "",
            "query_string": query.encode(),
            "headers": [(b"authorization", authorization.encode())] if authorization else [],
        },
        receive,
        send,
    )
    start, body = (call.args[0] for call in send.await_args_list)
    headers = dict(start["headers"])
    content = body["body"]
    if headers[b"content-type"].startswith(b"application/json"):
        content = json.loads(content)
    return start["status"], headers, content


class PlayerDossierExportTests(IsolatedAsyncioTestCase):
    """Exercise the player's private export route across all file formats."""

    def setUp(self):
        secret = "player-dossier-export-fixture"
        self.enterContext(patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": secret}))
        self.authorization = "Bearer " + issue_session(91, secret, now=int(time.time()))
        self.current = SimpleNamespace(character_id=7)
        dossier = DossierView(7, "Куби Номи", 1, "active", 1, {"profile": {"name": "Куби Номи"}})
        self.queries = SimpleNamespace(
            get_current=AsyncMock(return_value=self.current), get_dossier=AsyncMock(return_value=dossier)
        )
        self.membership = AsyncMock(return_value=MembershipStatus(8, True, "membership", None))
        services = SimpleNamespace(
            character_queries=self.queries,
            identity=SimpleNamespace(get_presentation_mode=AsyncMock(return_value=False)),
            dossier_exports=DossierExportService(self.queries, ExportMemoryCache(), DossierExportRenderer()),
            shinobipass=SimpleNamespace(
                status=self.membership, appearance=SimpleNamespace(editor=AsyncMock(return_value={}))
            ),
            attachments=SimpleNamespace(
                list_for_target=AsyncMock(return_value=SimpleNamespace(main_attachment_id=None))
            ),
        )
        self.app = FastAPI()
        self.app.state.runtime = SimpleNamespace(services=services)
        self.identity = services.identity
        self.app.include_router(dossier_router)

    async def test_presentation_mode_keeps_full_export_available(self):
        self.identity.get_presentation_mode.return_value = True
        code, headers, body = await _get(self.app, "/app/player/dossier/export/txt", self.authorization)
        self.assertEqual(200, code)
        self.assertEqual(b"private, no-store", headers[b"cache-control"])
        self.assertIn("Куби Номи".encode(), body)

    async def test_export_delivers_all_three_formats_for_the_owned_character(self):
        formats = (
            ("txt", b"text/plain; charset=utf-8", "Досье Куби Номи".encode()),
            ("pdf", b"application/pdf", b"%PDF-"),
            ("docx", b"application/vnd.openxmlformats-officedocument.wordprocessingml.document", b"PK\x03\x04"),
        )
        for extension, mime, signature in formats:
            with self.subTest(format=extension):
                path = f"/app/player/dossier/export/{extension}?character_id=8"
                code, headers, body = await _get(self.app, path, self.authorization)
                self.assertEqual(200, code)
                self.assertEqual(mime, headers[b"content-type"])
                self.assertEqual(b"private, no-store", headers[b"cache-control"])
                self.assertEqual(
                    f"attachment; filename*=UTF-8''Досье Куби Номи.{extension}",
                    unquote(headers[b"content-disposition"].decode()),
                )
                self.assertTrue(body.startswith(signature))
                self.queries.get_dossier.assert_awaited_with(telegram_id=91, character_id=7)

    async def test_export_requires_a_current_pass_and_a_supported_format(self):
        path = "/app/player/dossier/export/txt"
        self.assertEqual(401, (await _get(self.app, path))[0])
        self.membership.return_value = MembershipStatus(8, False, "none", None)
        self.assertEqual(403, (await _get(self.app, path, self.authorization))[0])
        self.membership.return_value = MembershipStatus(8, True, "membership", None)
        unsupported = "/app/player/dossier/export/html"
        self.assertEqual(422, (await _get(self.app, unsupported, self.authorization))[0])
        self.queries.get_current.assert_not_awaited()

    async def test_export_withholds_the_file_when_the_active_character_changes(self):
        self.queries.get_current.side_effect = (self.current, None)
        path = "/app/player/dossier/export/txt"
        code, headers, _ = await _get(self.app, path, self.authorization)
        self.assertEqual(404, code)
        self.assertNotIn(b"content-disposition", headers)
        self.queries.get_dossier.assert_awaited_with(telegram_id=91, character_id=7)


class PlayerAccessTests(IsolatedAsyncioTestCase):
    async def test_statistics_routes_require_a_current_pass_even_for_an_archived_character(self):
        summary = {"characters": [{"character_id": 42, "name": "Шиноби", "status": "archived"}]}
        queries = SimpleNamespace(
            get_player_statistics=AsyncMock(return_value=summary),
            get_player_statistics_history=AsyncMock(return_value={"items": [], "next_offset": None}),
        )
        status = AsyncMock(return_value=MembershipStatus(8, True, "administrator", None))
        app = FastAPI()
        app.state.runtime = SimpleNamespace(
            services=SimpleNamespace(
                character_queries=queries,
                shinobipass=SimpleNamespace(status=status),
            )
        )
        app.include_router(router)
        path = "/app/player/account/statistics"
        secret = "player-statistics-fixture"
        authorization = "Bearer " + issue_session(91, secret, now=int(time.time()))
        with patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": secret}):
            self.assertEqual(401, (await _get(app, path))[0])
            code, headers, body = await _get(app, path + "?character_id=42", authorization)
            self.assertEqual(200, code)
            self.assertEqual(b"private, no-store", headers[b"cache-control"])
            self.assertEqual("42", body["characters"][0]["character_id"])
            queries.get_player_statistics.assert_awaited_once_with(telegram_id=91, character_id=42)
            self.assertEqual(200, (await _get(app, path + "/posts?character_id=42&offset=12", authorization))[0])
            queries.get_player_statistics_history.assert_awaited_once_with(
                telegram_id=91, kind="posts", character_id=42, offset=12
            )
            queries.get_player_statistics_history.side_effect = CharacterNotFoundError(43)
            code, headers, _ = await _get(app, path + "/posts?character_id=43", authorization)
            self.assertEqual(404, code)
            self.assertEqual(b"private, no-store", headers[b"cache-control"])
            status.return_value = MembershipStatus(8, False, "none", None)
            self.assertEqual(403, (await _get(app, path + "/posts?character_id=42", authorization))[0])

    async def test_workspace_switch_checks_roles_and_membership_independently(self):
        actor = SimpleNamespace(is_superadmin=False, admin_village_ids=(), is_questionnaire_reviewer=False)
        services = SimpleNamespace(
            identity=SimpleNamespace(get_actor=AsyncMock(return_value=actor)),
            shinobipass=SimpleNamespace(status=AsyncMock(return_value=MembershipStatus(8, True, "membership", None))),
        )
        app = FastAPI()
        app.state.runtime = SimpleNamespace(services=services)
        app.include_router(router)
        path = "/app/player/workspaces"
        secret = "workspace-fixture"
        authorization = "Bearer " + issue_session(91, secret, now=int(time.time()))
        with patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": secret}):
            self.assertEqual(401, (await _get(app, path))[0])
            self.assertEqual({"admin": False, "player": True}, (await _get(app, path, authorization))[2])
            actor.is_questionnaire_reviewer = True
            services.shinobipass.status.return_value = MembershipStatus(8, False, "none", None)
            self.assertEqual(403, (await _get(app, path, authorization))[0])
            actor.admin_village_ids = (2,)
            services.shinobipass.status.return_value = MembershipStatus(8, True, "administrator", None)
            self.assertEqual({"admin": True, "player": True}, (await _get(app, path, authorization))[2])

    async def test_account_and_village_use_the_callers_public_projection(self):
        actor = SimpleNamespace(is_superadmin=True, admin_village_ids=(), is_questionnaire_reviewer=False)
        services = SimpleNamespace(
            identity=SimpleNamespace(
                get_actor=AsyncMock(return_value=actor),
                get_player_profile=AsyncMock(return_value={"first_name": "Юки", "username": "yuki"}),
            ),
            shinobipass=SimpleNamespace(
                status=AsyncMock(return_value=MembershipStatus(8, True, "administrator", None))
            ),
            character_queries=SimpleNamespace(get_current=AsyncMock(return_value=None)),
            villages=SimpleNamespace(
                get_my_village=AsyncMock(return_value=None),
                get_section=AsyncMock(
                    return_value={
                        "items": [{"name": "Хару", "rank_name": "Генин", "profile_url": "tg://user?id=92"}],
                        "next_cursor": 12,
                    }
                ),
            ),
        )
        app = FastAPI()
        app.state.runtime = SimpleNamespace(services=services)
        app.include_router(router)
        secret = "workspace-fixture"
        authorization = "Bearer " + issue_session(91, secret, now=int(time.time()))
        with patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": secret}):
            code, headers, account = await _get(app, "/app/player/account", authorization)
            self.assertEqual(200, code)
            self.assertIn(b"no-store", headers[b"cache-control"])
            self.assertIsNone(account["character"])
            self.assertEqual(["superadmin"], account["roles"])
            services.identity.get_player_profile.assert_awaited_once_with(telegram_id=91)
            self.assertEqual({"village": None}, (await _get(app, "/app/player/village", authorization))[2])
            services.villages.get_section.assert_not_awaited()
            services.villages.get_my_village.return_value = SimpleNamespace(
                village_id=2,
                name="Коноха",
                data={"full_name": "Конохагакуре", "active_characters": 15, "budget_ryo": 99},
            )
            _, _, village = await _get(app, "/app/player/village", authorization)
            self.assertEqual(
                {
                    "village": {"name": "Коноха", "full_name": "Конохагакуре", "active_characters": 15},
                    "roster": [{"name": "Хару", "rank": "Генин"}],
                    "next_cursor": 12,
                },
                village,
            )
            services.villages.get_section.assert_awaited_once_with(
                telegram_id=91, village_id=2, section="shinobi", cursor=0, limit=12
            )
            services.shinobipass.status.return_value = MembershipStatus(8, False, "none", None)
            for entry in ("account", "village"):
                self.assertEqual(403, (await _get(app, "/app/player/" + entry, authorization))[0])

    async def test_one_web_session_does_not_keep_membership_after_revocation(self):
        expires_at = datetime(2030, 1, 1, tzinfo=timezone.utc)
        status = AsyncMock(return_value=MembershipStatus(8, True, "membership", expires_at))
        app = FastAPI()
        app.state.runtime = SimpleNamespace(services=SimpleNamespace(shinobipass=SimpleNamespace(status=status)))
        app.include_router(router)

        @app.get("/app/player/fixture")
        async def fixture(telegram_id: PlayerIdentity):
            return {"telegram_id": telegram_id}

        secret = "player-access-fixture"
        authorization = "Bearer " + issue_session(91, secret, now=int(time.time()))
        with patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": secret, "WORLD_MAP_ENABLED": "0"}):
            self.assertEqual(401, (await _get(app, "/app/player/session"))[0])
            status.assert_not_awaited()
            code, headers, session = await _get(app, "/app/player/session", authorization)
            self.assertEqual(200, code)
            self.assertEqual(
                {"source": "membership", "expires_at": expires_at.isoformat(), "world_map_url": None}, session
            )
            with patch.dict("os.environ", {"WORLD_MAP_ENABLED": "1"}):
                _, _, enabled = await _get(app, "/app/player/session", authorization)
                self.assertEqual("/app/map?from=player", enabled["world_map_url"])
            self.assertIn(b"no-store", headers[b"cache-control"])
            self.assertEqual({"telegram_id": 91}, (await _get(app, "/app/player/fixture", authorization))[2])
            status.return_value = MembershipStatus(8, False, "none", expires_at)
            self.assertEqual(403, (await _get(app, "/app/player/fixture", authorization))[0])
            status.return_value = MembershipStatus(8, True, "administrator", None)
            self.assertEqual({"telegram_id": 91}, (await _get(app, "/app/player/fixture", authorization))[2])
            status.assert_awaited_with(telegram_id=91)
