"""Verify authenticated text and multi-section dossier proposals with real stored data."""

import asyncio
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import sqlalchemy as sa

from sw_bot.bootstrap.services import create_services
from sw_bot.config import SWAPIConfig
from sw_bot.database import models as db
from sw_bot.interfaces.http.factory import create_app
from sw_bot.interfaces.http.web_session import issue_session
from tests.business.documents import MemoryDocumentStore
from tests.business.storage import SqlManager
from tests.business.test_dossier_exports import ExportMemoryCache
from tests.ui.mini_app_fixture import seed

BASE = "/app/player/dossier"
SECRET = "dossier-workspace-tests"


class DossierWorkspaceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": SECRET}))
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        seed(self.manager)
        self.services = create_services(self.manager, documents=MemoryDocumentStore(), export_cache=ExportMemoryCache())
        self.app = create_app(SWAPIConfig.get_example())
        self.app.state.runtime = SimpleNamespace(services=self.services)

    async def request(self, route, body=None, *, telegram_id=801, expected=200):
        """Drive the Mini App's real routes using a signed local session."""
        method = "POST" if body is not None else "GET"
        path, _, query = route.partition("?")
        token = issue_session(telegram_id, SECRET, now=int(time.time()))
        headers = [(b"authorization", ("Bearer " + token).encode())]
        payload = json.dumps(body, ensure_ascii=False).encode() if body is not None else b""
        if body is not None:
            headers.append((b"content-type", b"application/json"))
        send = AsyncMock()
        receive = asyncio.Queue()
        receive.put_nowait({"type": "http.request", "body": payload, "more_body": False})
        await self.app(
            {
                "type": "http",
                "asgi": {"version": "3.0", "spec_version": "2.4"},
                "scheme": "http",
                "method": method,
                "path": path,
                "root_path": "",
                "query_string": query.encode(),
                "headers": headers,
                "client": ("127.0.0.1", 40201),
                "server": ("127.0.0.1", 80),
            },
            receive.get,
            send,
        )
        start, *parts = (call.args[0] for call in send.await_args_list)
        content = b"".join(part["body"] for part in parts)
        self.assertEqual(expected, start["status"], content.decode(errors="replace"))
        return (
            json.loads(content)
            if dict(start["headers"]).get(b"content-type", b"").startswith(b"application/json")
            else content
        )

    async def test_raw_matches_export_and_submits_two_edits_together(self):
        source = await self.request(BASE + "/raw")
        export = await self.request(BASE + "/export/txt")
        self.assertEqual(source["text"], export.decode())
        self.assertIn("Возраст: 21", source["text"])
        self.assertIn("153200 рё", source["text"])
        patch_body = {
            "character_id": source["character_id"],
            "revision": source["revision"],
            "section": "all",
            "text": source["text"].replace("Возраст: 21", "Возраст: 22").replace("153200 рё", "153202 рё"),
            "submission_key": "raw-two-edits",
        }
        preview = await self.request(BASE + "/raw/preview", patch_body)
        self.assertEqual(2, len({row["section"] for row in preview["changes"]}))
        command = {**patch_body, "proof": preview["proof"]}
        submitted = (await self.request(BASE + "/raw/submit", command))["request"]
        replayed = (await self.request(BASE + "/raw/submit", command))["request"]
        self.assertEqual(submitted["id"], replayed["id"])
        with self.manager.engine.connect() as conn:
            self.assertEqual(21, conn.scalar(sa.select(db.Character.age).where(db.Character.character_id == 41)))
            self.assertEqual(1, conn.scalar(sa.select(sa.func.count()).select_from(db.Request)))
        await self.services.workflow.approve_request(telegram_id=803, request_id=int(submitted["id"]))
        with self.manager.engine.connect() as conn:
            self.assertEqual(22, conn.scalar(sa.select(db.Character.age).where(db.Character.character_id == 41)))
            self.assertEqual(153202, conn.scalar(sa.select(db.WalletTransaction.balance_after_ryo)))

    async def test_raw_rejects_foreign_scope_proof_and_stale_template(self):
        await self.request(BASE + "/raw", telegram_id=802, expected=403)
        overview = await self.request(BASE + "/raw?section=overview")
        full = await self.request(BASE + "/raw")
        self.assertNotEqual(overview["text"], full["text"])
        command = {
            "character_id": "41",
            "revision": overview["revision"],
            "section": "overview",
            "text": overview["text"].replace("Возраст: 21", "Возраст: 22"),
            "submission_key": "raw-invalid",
        }
        await self.request(BASE + "/raw/preview", {**command, "text": full["text"]}, expected=400)
        await self.request(BASE + "/raw/preview", {**command, "text": "Возраст: 22"}, expected=400)
        await self.request(BASE + "/raw/preview", {**command, "character_id": "42"}, expected=403)
        await self.request(BASE + "/raw/submit", {**command, "proof": "a" * 64 + "." + "b" * 64}, expected=409)
        preview = await self.request(BASE + "/raw/preview", command)
        with self.manager.engine.begin() as conn:
            conn.execute(sa.update(db.Character).where(db.Character.character_id == 41).values(age=24))
        await self.request(BASE + "/raw/submit", {**command, "proof": preview["proof"]}, expected=409)
        with self.manager.engine.connect() as conn:
            self.assertEqual(0, conn.scalar(sa.select(sa.func.count()).select_from(db.Request)))

    async def test_raw_displays_paragraph_changes_in_personal_features(self):
        original = "Слышит движение в лесу.\nРаспознаёт шаги."
        replacement = original.replace("\n", "\n\n")
        with self.manager.engine.begin() as conn:
            conn.execute(sa.update(db.CharacterFeature).values(description=original))
        source = await self.request(BASE + "/raw?section=features")
        preview = await self.request(
            BASE + "/raw/preview",
            {
                "character_id": "41",
                "revision": source["revision"],
                "section": "features",
                "text": source["text"].replace(original, replacement),
                "submission_key": "raw-paragraph",
            },
        )
        self.assertIn(replacement, preview["changes"][0]["after"])

    async def test_raw_updates_craft_and_sealed_owners_without_changing_their_techniques(self):
        with self.manager.engine.begin() as conn:
            conn.execute(sa.update(db.Character).where(db.Character.character_id == 44).values(name="Шираюки Бенико"))
            conn.execute(sa.update(db.ItemTemplate).where(db.ItemTemplate.item_template_id == 4).values(weight=1))
            conn.execute(
                sa.update(db.CombatTechnique).where(db.CombatTechnique.combat_technique_id == 52).values(rank="B")
            )
            conn.execute(sa.update(db.SealedTechnique).values(is_artisan_prepared=True))
            conn.execute(
                sa.insert(db.ItemModification).values(
                    inventory_item_id=3,
                    modification_type="craft",
                    name="Ремесленная вставка",
                    description="Описание.",
                    technique_owner_character_id=42,
                    technique_owner_ninjutsu=4,
                )
            )
        source = await self.request(BASE + "/raw?section=equipment")
        previous = "Владелец техники: Юки Сай (Нин = 4)"
        self.assertEqual(source["text"].count(previous), 2)
        patch_body = {
            "character_id": "41",
            "revision": source["revision"],
            "section": "equipment",
            "text": source["text"].replace(previous, "Владелец техники: Шираюки Бенико (Нин = 4,25)"),
            "submission_key": "owner-attribution",
        }
        await self.request(
            BASE + "/raw/preview",
            {**patch_body, "text": patch_body["text"].replace("Шираюки Бенико", "Неизвестный персонаж")},
            expected=400,
        )
        diff = await self.request(BASE + "/raw/preview", patch_body)
        self.assertEqual(len(diff["changes"]), 2)
        submitted = await self.request(BASE + "/raw/submit", {**patch_body, "proof": diff["proof"]})
        await self.services.workflow.approve_request(telegram_id=803, request_id=int(submitted["request"]["id"]))
        with self.manager.engine.connect() as conn:
            craft = (
                conn.execute(sa.select(db.ItemModification).where(db.ItemModification.modification_type == "craft"))
                .mappings()
                .one()
            )
            sealed = (
                conn.execute(sa.select(db.SealedTechnique).where(db.SealedTechnique.consumed_at.is_(None)))
                .mappings()
                .one()
            )
        self.assertEqual((44, "4.250"), (craft["technique_owner_character_id"], str(craft["technique_owner_ninjutsu"])))
        self.assertEqual(
            (44, "4.250", 51, 52),
            (
                sealed["technique_owner_character_id"],
                str(sealed["technique_owner_ninjutsu"]),
                sealed["technique_id"],
                sealed["sealing_technique_id"],
            ),
        )

    async def test_export_sends_to_the_authenticated_chat(self):
        for extension, signature in (("txt", "Досье".encode()), ("pdf", b"%PDF-"), ("docx", b"PK")):
            with self.subTest(format=extension):
                with patch("sw_bot.interfaces.http.player_dossier.deliver_dossier_document", AsyncMock()) as deliver:
                    await self.request(BASE + f"/export/{extension}/send", {}, expected=204)
                    recipient, data, name = deliver.await_args.args
                    self.assertEqual(801, recipient)
                    self.assertTrue(data.startswith(signature))
                    self.assertTrue(name.endswith("." + extension))
                    await self.request(BASE + f"/export/{extension}/send", {}, telegram_id=802, expected=403)
                    self.assertEqual(1, deliver.await_count)

    async def forms_command(self):
        stats = await self.request("/app/player/sections/stats/edit")
        wallet = await self.request("/app/player/sections/equipment/edit")
        return {
            "character_id": "41",
            "submission_key": "all-forms",
            "reason": "Обновление после миссии",
            "profile": {"profile_version": 1, "changes": {"age": 23}},
            "sections": {
                "stats": {
                    "character_id": "41",
                    "revision": stats["revision"],
                    "submission_key": "stats",
                    "changes": {"stat:7:base": "61"},
                    "additions": [],
                },
                "equipment": {
                    "character_id": "41",
                    "revision": wallet["revision"],
                    "submission_key": "equipment",
                    "changes": {"wallet": "153215"},
                    "additions": [],
                },
            },
        }

    async def test_form_edits_use_one_projection_request_and_approval(self):
        command = await self.forms_command()
        preview = await self.request(BASE + "/changes/preview", command)
        self.assertEqual(3, len({row["section"] for row in preview["changes"]}))
        body = {**command, "proof": preview["proof"]}
        saved = (await self.request(BASE + "/changes/submit", body))["request"]
        repeated = (await self.request(BASE + "/changes/submit", body))["request"]
        self.assertEqual(saved, repeated)
        with self.manager.engine.connect() as conn:
            self.assertEqual(1, conn.scalar(sa.select(sa.func.count()).select_from(db.Request)))
            self.assertEqual(153200, conn.scalar(sa.select(db.CharacterWallet.balance_ryo)))
        await self.services.workflow.approve_request(telegram_id=803, request_id=int(saved["id"]))
        with self.manager.engine.connect() as conn:
            self.assertEqual(153215, conn.scalar(sa.select(db.WalletTransaction.balance_after_ryo)))
            self.assertEqual(23, conn.scalar(sa.select(db.Character.age).where(db.Character.character_id == 41)))
            self.assertEqual(
                61, conn.scalar(sa.select(db.CharacterStat.base_value).where(db.CharacterStat.stat_type_id == 7))
            )

    async def test_stale_form_section_blocks_submission_for_the_whole_draft(self):
        command = await self.forms_command()
        proof = (await self.request(BASE + "/changes/preview", command))["proof"]
        with self.manager.engine.begin() as conn:
            conn.execute(sa.update(db.CharacterStat).where(db.CharacterStat.stat_type_id == 7).values(base_value=59))
        await self.request(BASE + "/changes/submit", {**command, "proof": proof}, expected=409)
        with self.manager.engine.connect() as conn:
            self.assertEqual(0, conn.scalar(sa.select(sa.func.count()).select_from(db.Request)))
