"""Subscription administration, presentation and publication journeys use real service checks."""

from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.application.ports.documents import DocumentStorageError
from sw_bot.bootstrap.services import create_services
from sw_bot.database import models as db
from sw_bot.interfaces.telegram.dossier_view import render_dossier_category
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business import test_workflow as fixture
from tests.business.documents import MemoryDocumentStore
from tests.services.test_attachments import PNG


class ShinobipassFlowTests(IsolatedAsyncioTestCase):
    def setUp(self):
        fixture.WorkflowTests.setUp(self)
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.TelegramUser).where(db.TelegramUser.user_id == 3).values(is_superadmin=True)
            )
        self.services = create_services(self.manager, documents=MemoryDocumentStore())
        self.message = SimpleNamespace(
            answer=AsyncMock(),
            text=None,
            chat=SimpleNamespace(id=101, type="private"),
            from_user=SimpleNamespace(id=101),
            photo=None,
            document=None,
        )

    async def route(self, parts, telegram_id=103):
        from sw_bot.interfaces.telegram.handlers.shinobipass import handle_callback

        await handle_callback(self.message, self.services, telegram_id, parts)

    async def input(self, text, telegram_id=103):
        from sw_bot.interfaces.telegram.handlers.shinobipass import handle_message

        self.message.text = text
        current = await self.services.conversations.get(telegram_id=telegram_id)
        self.assertTrue(await handle_message(self.message, self.services, telegram_id, current))

    async def confirm(self, telegram_id=103):
        current = await self.services.conversations.get(telegram_id=telegram_id)
        parts = ["confirm", str(current.draft_id), str(current.revision)]
        await self.route(parts, telegram_id)
        return parts

    async def test_grant_and_revoke_are_confirmed_and_stale_buttons_do_not_renew(self):
        await self.route(["grant", "1"])
        await self.input("30 Подтверждение доступа")
        self.assertFalse((await self.services.shinobipass.status(telegram_id=101)).active)
        parts = await self.confirm()
        granted = await self.services.shinobipass.status(telegram_id=101)
        self.assertTrue(granted.active)
        with self.assertRaises(ConflictError):
            await self.route(parts)
        self.assertEqual(granted.expires_at, (await self.services.shinobipass.status(telegram_id=101)).expires_at)
        await self.route(["revoke", "1"])
        await self.input("Доступ отозван")
        self.assertTrue((await self.services.shinobipass.status(telegram_id=101)).active)
        await self.confirm()
        self.assertFalse((await self.services.shinobipass.status(telegram_id=101)).active)

    async def test_non_superadmin_cannot_open_grant_or_publication_forms(self):
        for parts in (["grant", "1"], ["new", "exclusive"]):
            with self.assertRaises(AccessDeniedError):
                await self.route(parts, telegram_id=102)

    async def test_player_workspace_link_requires_active_membership(self):
        async def links():
            await self.route([], telegram_id=101)
            markup = self.message.answer.call_args.kwargs["reply_markup"]
            return [button.web_app.url for row in markup.inline_keyboard for button in row if button.web_app]

        with patch.dict("os.environ", {"DOSSIER_EDITOR_URL": "https://shinobi.example/app/dossier"}):
            self.assertEqual([], await links())
            await self.services.shinobipass.grant(
                telegram_id=103, user_id=1, days=30, reason="Проверка кабинета", operation_key="test-player"
            )
            self.assertEqual(["https://shinobi.example/app/player"], await links())

    async def test_publish_preview_release_and_member_only_body(self):
        await self.route(["new", "early_access"])
        await self.input("test_feature\nНовая фича\nОписание раннего доступа")
        self.assertEqual([], await self.services.shinobipass.content.list(telegram_id=101))
        await self.confirm()
        post = (await self.services.shinobipass.content.list(telegram_id=101))[0]
        with self.assertRaises(ApplicationValidationError):
            await self.route(["post", str(post["content_id"])], telegram_id=101)
        await self.route(["release", str(post["content_id"])])
        await self.confirm()
        await self.route(["post", str(post["content_id"])], telegram_id=101)
        self.assertIn("Описание раннего доступа", self.message.answer.call_args.args[0])

    async def test_publication_format_and_schedule(self):
        from aiogram.types import MessageEntity

        from sw_bot.interfaces.telegram.notifications import make_sender
        from sw_bot.interfaces.telegram.publication_text import parts, units

        await self.route(["new", "early_access", "admins", "later"])
        prefix = "20.12.2099 12:45\nsway\n"
        body = "🌀 Вход\n  Открыть"
        self.message.entities = [
            MessageEntity(
                type="text_link", url="https://sway.jesusya.org", offset=units(prefix + "🌀 Вход\n  "), length=7
            )
        ]
        await self.input(prefix + body)
        await self.confirm()
        entry = (await self.services.shinobipass.content.list(telegram_id=103))[0]
        self.assertEqual(entry["publish_at"].hour, 9)
        self.assertEqual(entry["audience"], "admins")
        payload = await self.services.shinobipass.content.get(telegram_id=103, content_id=entry["content_id"])
        bot = SimpleNamespace(send_message=AsyncMock())
        await make_sender(bot)(
            SimpleNamespace(telegram_id=102, event_type="pass_publication", payload=payload, request_id=None)
        )
        kwargs = bot.send_message.call_args.kwargs
        self.assertEqual(kwargs["text"], body)
        self.assertEqual(kwargs["entities"][0].extract_from(body), "Открыть")
        self.assertEqual(kwargs["entities"][0].url, "https://sway.jesusya.org")
        long = "🌿" * 9000
        chunks = list(parts(dict(title="A", body=long, entities=[dict(type="bold", offset=2, length=units(long))])))
        self.assertEqual("".join(c[0] for c in chunks), "A\n" + long)
        self.assertEqual(sum(c[1][0].length for c in chunks), units(long))

    async def test_appearance_editor_persists_literal_fields(self):
        with self.assertRaises(ApplicationValidationError):
            await self.route(["appearance", "11"], telegram_id=101)
        await self.services.shinobipass.grant(telegram_id=103, user_id=1, days=30, reason="Тест", operation_key="test")
        await self.route(["theme", "11", "shadow"], telegram_id=101)
        await self.route(["field", "11", "tagline"], telegram_id=101)
        await self.input("<b>Мой путь</b>", telegram_id=101)
        appearance = await self.services.shinobipass.appearance.get(telegram_id=101, character_id=11)
        self.assertEqual("shadow", appearance["theme"])
        rendered = render_dossier_category("overview", {"profile": {"name": "Куби"}}, appearance=appearance)
        self.assertIn("🌑", rendered)
        self.assertIn("<b>Мой путь</b>", rendered)
        self.assertIn("Имя: Куби", rendered)

    async def test_menu_routes_to_membership_and_leaving_form_discards_pending_input(self):
        from sw_bot.interfaces.telegram.handlers.application import on_message
        from sw_bot.messages import text

        await self.route(["grant", "1"])
        self.message.from_user.id = 103
        self.message.text = text("shinobipass.menu")
        await on_message(self.message, self.services)
        self.assertIn("SHINOBIPASS", self.message.answer.call_args.args[0])
        self.assertIsNone(await self.services.conversations.get(telegram_id=103))

    async def test_failed_free_upload_can_be_cancelled_from_gallery_after_confirmation(self):
        from sw_bot.interfaces.telegram.handlers import forms

        with patch.object(self.services.documents, "put", new=AsyncMock(side_effect=DocumentStorageError)):
            with self.assertRaises(DocumentStorageError):
                await self.services.attachments.upload(
                    telegram_id=101,
                    target_kind="character",
                    target_id=11,
                    content=PNG,
                    filename="photo.png",
                    submission_key="old-form",
                )
        await forms.handle_form_callback(self.message, self.services, 101, "files", ["c", "11", "all", "0"])
        buttons = [b for row in self.message.answer.call_args.kwargs["reply_markup"].inline_keyboard for b in row]
        self.assertTrue(any(button.callback_data == "sw:filepending:c:11" for button in buttons))
        await forms.handle_form_callback(self.message, self.services, 101, "filepending", ["c", "11"])
        self.assertEqual(
            1,
            (
                await self.services.attachments.list_for_target(telegram_id=101, target_kind="character", target_id=11)
            ).pending_count,
        )
        state = await self.services.conversations.get(telegram_id=101)
        await forms.handle_form_callback(
            self.message, self.services, 101, "f", [str(state.draft_id), str(state.revision), "0"]
        )
        page = await self.services.attachments.list_for_target(telegram_id=101, target_kind="character", target_id=11)
        self.assertEqual(0, page.pending_count)
