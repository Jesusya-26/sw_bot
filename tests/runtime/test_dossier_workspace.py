"""Verify authenticated text and multi-section dossier proposals with real stored data."""

import asyncio
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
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
ADMIN = "/app/admin/characters/41/dossier"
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

    async def test_presentation_mode_returns_original_data_and_leaves_source_views_available(self):
        state = await self.request(BASE + "/presentation", {"enabled": True})
        self.assertTrue(state["enabled"])
        with patch(
            "sw_bot.interfaces.http.player_dossier.cabinet_appearance",
            new=AsyncMock(return_value={"title": "secret"}),
        ):
            own = await self.request(BASE)
        self.assertTrue(own["character"]["presentation_mode"])
        self.assertEqual({"title": "secret"}, own["character"]["appearance"])
        await self.request(BASE + "/raw")
        await self.request(BASE + "/export/txt")
        await self.request(BASE + "/post-sources")
        state = await self.request(BASE + "/presentation", {"enabled": False})
        self.assertFalse(state["enabled"])
        regular = (await self.request(BASE))["character"]
        self.assertFalse(regular["presentation_mode"])
        self.assertEqual(regular["profile"], own["character"]["profile"])
        self.assertEqual(regular["sections"], own["character"]["sections"])

    async def request(self, route, body=None, *, telegram_id=801, expected=200):
        """Drive the Mini App's real routes using a signed local session."""
        method = "POST" if body is not None else "GET"
        path, _, query = route.partition("?")
        token = issue_session(telegram_id, SECRET, now=int(time.time()))
        headers = [(b"authorization", ("Bearer " + token).encode())]
        payload = b""
        if isinstance(body, bytes):
            payload = body
            headers.append((b"content-type", b"application/octet-stream"))
        elif body is not None:
            payload = json.dumps(body, ensure_ascii=False).encode()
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

    async def test_personal_puppets_group_modules_and_count_slots_without_catalog_entries(self):
        endpoint = BASE + "/puppets"
        with self.manager.engine.begin() as conn:
            template = conn.execute(
                sa.insert(db.ItemTemplate)
                .values(code="test-module", name="Модуль")
                .returning(db.ItemTemplate.item_template_id)
            ).scalar_one()
            conn.execute(
                sa.insert(db.PuppetComponentProfile).values(
                    item_template_id=template, component_kind="other", slot_cost=3
                )
            )
            module = conn.execute(
                sa.insert(db.InventoryItem)
                .values(character_id=41, item_template_id=template, location="carried", quantity=2)
                .returning(db.InventoryItem.inventory_item_id)
            ).scalar_one()
            count = conn.scalar(sa.select(sa.func.count()).select_from(db.ItemTemplate))
        first = await self.request(endpoint, {"action": "create", "name": "Кукла", "description": "Первая"})
        second = await self.request(endpoint, {"action": "create", "name": "Запасная", "description": ""})
        await self.request(endpoint, {"action": "move", "puppet_id": first["id"], "item_id": str(module)})
        state = await self.request(endpoint)
        self.assertEqual([(first["id"], 6), (second["id"], 0)], [(p["id"], p["slots"]) for p in state["puppets"]])
        await self.request(endpoint, {"action": "move", "puppet_id": second["id"], "item_id": str(module)})
        await self.request(
            endpoint,
            {"action": "move", "puppet_id": first["id"], "item_id": str(module)},
            telegram_id=805,
            expected=409,
        )
        state = await self.request(endpoint)
        self.assertEqual([0, 6], [p["slots"] for p in state["puppets"]])
        await self.request(endpoint, {"action": "move", "puppet_id": None, "item_id": str(module)})
        state = await self.request(endpoint)
        self.assertEqual([0, 0], [p["slots"] for p in state["puppets"]])
        self.assertIn(str(module), {item["id"] for item in state["available"]})
        with self.manager.engine.connect() as conn:
            self.assertEqual(count, conn.scalar(sa.select(sa.func.count()).select_from(db.ItemTemplate)))

    async def test_admin_target_upload_is_reviewed_for_another_character(self):
        template = await self.request(ADMIN + "/target", telegram_id=804)
        self.assertIn("Досье персонажа #41", template["text"])
        text = "[Профиль]\nВозраст: 22\n[Кошелёк]\nБаланс: 153202"
        upload = await self.request(ADMIN + "/target/extract?filename=dossier.txt", text.encode(), telegram_id=804)
        self.assertEqual(text, upload["text"])
        patch_body = {"character_id": "41", "text": text, "submission_key": "staff-target"}
        preview = await self.request(ADMIN + "/target/preview", patch_body, telegram_id=804)
        self.assertEqual(2, len(preview["changes"]))
        command = {**patch_body, "proof": preview["proof"]}
        item = (await self.request(ADMIN + "/target/submit", command, telegram_id=804))["request"]
        replay = (await self.request(ADMIN + "/target/submit", command, telegram_id=804))["request"]
        self.assertEqual(item["id"], replay["id"])
        with self.manager.engine.connect() as conn:
            row = conn.execute(sa.select(db.Request).where(db.Request.request_id == int(item["id"]))).mappings().one()
            self.assertEqual((804, 41), (row["submitter_user_id"], row["subject_character_id"]))
            self.assertEqual(21, conn.scalar(sa.select(db.Character.age).where(db.Character.character_id == 41)))
        await self.services.workflow.approve_request(telegram_id=803, request_id=int(item["id"]))
        with self.manager.engine.connect() as conn:
            self.assertEqual(22, conn.scalar(sa.select(db.Character.age).where(db.Character.character_id == 41)))
            self.assertEqual(153202, conn.scalar(sa.select(db.WalletTransaction.balance_after_ryo)))

    async def test_target_import_adds_personal_puppets_for_owner_and_admin(self):
        with self.manager.engine.begin() as conn:
            template = conn.execute(
                sa.insert(db.ItemTemplate)
                .values(code="target-module", name="Привод")
                .returning(db.ItemTemplate.item_template_id)
            ).scalar_one()
            conn.execute(
                sa.insert(db.PuppetComponentProfile).values(
                    item_template_id=template, component_kind="other", slot_cost=3
                )
            )
            count = conn.scalar(sa.select(sa.func.count()).select_from(db.ItemTemplate))
        existing = await self.request(BASE + "/puppets", {"action": "create", "name": "Старая"})
        text = "Досье персонажа #41\nМарионетка «Лиса»:\n• Привод ×2"
        service = self.services.dossier_changes
        preview = await service.preview_target(telegram_id=801, character_id=41, text=text)
        item = await service.submit_target(
            telegram_id=801,
            character_id=41,
            text=text,
            proof=preview["proof"],
            reason="Импорт марионетки",
        )
        self.assertEqual([existing["id"]], [p["id"] for p in (await self.request(BASE + "/puppets"))["puppets"]])
        await self.services.workflow.approve_request(telegram_id=803, request_id=item.request_id)

        body = {
            "character_id": "41",
            "text": "[Снаряжение]\nМарионется «Ворон»:\n- Привод (99 слотов)\n[Профиль]\nВозраст: 22",
            "submission_key": "staff-puppets",
        }
        preview = await self.request(ADMIN + "/target/preview", body, telegram_id=804)
        self.assertEqual(2, len(preview["changes"]))
        self.assertIn("Ворон", str(preview["changes"]))
        self.assertIn("Слоты: 3", str(preview["changes"]))
        item = (await self.request(ADMIN + "/target/submit", {**body, "proof": preview["proof"]}, telegram_id=804))[
            "request"
        ]
        await self.services.workflow.approve_request(telegram_id=803, request_id=int(item["id"]))
        await self.services.workflow.approve_request(telegram_id=803, request_id=int(item["id"]))
        puppets = (await self.request(BASE + "/puppets"))["puppets"]
        self.assertEqual({"Старая": 0, "Лиса": 6, "Ворон": 3}, {p["name"]: p["slots"] for p in puppets})
        with self.manager.engine.connect() as conn:
            self.assertEqual(22, conn.scalar(sa.select(db.Character.age).where(db.Character.character_id == 41)))
            self.assertEqual(count, conn.scalar(sa.select(sa.func.count()).select_from(db.ItemTemplate)))

    async def test_target_puppet_blocks_invalid_scope_and_changed_component_cost(self):
        with self.manager.engine.begin() as conn:
            template = conn.execute(
                sa.insert(db.ItemTemplate)
                .values(code="cost-module", name="Привод")
                .returning(db.ItemTemplate.item_template_id)
            ).scalar_one()
            conn.execute(
                sa.insert(db.PuppetComponentProfile).values(
                    item_template_id=template, component_kind="other", slot_cost=2
                )
            )
        service = self.services.dossier_changes
        text = "Марионетка «Лиса»:\n• Привод ×2"
        for invalid in ("Досье персонажа #42\n" + text, text.replace("Привод", "Неизвестный модуль")):
            with self.assertRaises(ApplicationValidationError):
                await service.preview_target(telegram_id=801, character_id=41, text=invalid)
        preview = await service.preview_target(telegram_id=801, character_id=41, text=text)
        request = await service.submit_target(
            telegram_id=801,
            character_id=41,
            text=text,
            proof=preview["proof"],
            reason="Импорт марионетки",
        )
        with self.manager.engine.begin() as conn:
            conn.execute(
                sa.update(db.PuppetComponentProfile)
                .where(db.PuppetComponentProfile.item_template_id == template)
                .values(slot_cost=3)
            )
        with self.assertRaises(ConflictError):
            await self.services.workflow.approve_request(telegram_id=803, request_id=request.request_id)
        self.assertEqual([], (await self.request(BASE + "/puppets"))["puppets"])

    async def test_admin_raw_checks_scope_and_does_not_accept_another_preview(self):
        await self.request(ADMIN + "/raw", telegram_id=801, expected=403)
        await self.request(ADMIN.replace("/41/", "/42/") + "/target", telegram_id=804, expected=403)
        await self.request(ADMIN.replace("/41/", "/43/") + "/raw", telegram_id=804, expected=403)
        source = await self.request(ADMIN + "/raw?section=overview", telegram_id=804)
        patch_body = {
            "character_id": "41",
            "revision": source["revision"],
            "section": "overview",
            "text": source["text"].replace("Возраст: 21", "Возраст: 22"),
            "submission_key": "staff-raw",
        }
        preview = await self.request(ADMIN + "/raw/preview", patch_body, telegram_id=804)
        self.assertEqual(1, len(preview["changes"]))
        await self.request(ADMIN + "/raw/preview", {**patch_body, "character_id": "42"}, telegram_id=804, expected=422)
        command = {**patch_body, "proof": preview["proof"]}
        await self.request(BASE + "/raw/submit", command, expected=409)
        with self.manager.engine.begin() as conn:
            conn.execute(sa.delete(db.VillageAdmin).where(db.VillageAdmin.user_id == 804))
        await self.request(ADMIN + "/raw/submit", command, telegram_id=804, expected=403)
        preview = await self.request(ADMIN + "/raw/preview", patch_body, telegram_id=803)
        command = {**patch_body, "proof": preview["proof"]}
        item = (await self.request(ADMIN + "/raw/submit", command, telegram_id=803))["request"]
        await self.services.workflow.approve_request(telegram_id=803, request_id=int(item["id"]))
        with self.manager.engine.connect() as conn:
            self.assertEqual(22, conn.scalar(sa.select(db.Character.age).where(db.Character.character_id == 41)))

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
