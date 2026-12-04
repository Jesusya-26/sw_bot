"""User identity, onboarding and stale-button guards in the Telegram adapter."""

import importlib
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from sw_bot.application.errors import ConflictError
from sw_bot.application.identity import Actor


class TelegramApplicationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.handlers = importlib.import_module("sw_bot.interfaces.telegram.handlers.application")
        self.actor = Actor(1, False, False, frozenset())
        self.message = SimpleNamespace(
            from_user=SimpleNamespace(id=101, username="player", first_name="Player", last_name=None),
            chat=SimpleNamespace(type="private", id=101),
            answer=AsyncMock(),
            text="/start",
            document=None,
        )
        self.services = SimpleNamespace(
            identity=SimpleNamespace(
                ensure_user=AsyncMock(return_value=self.actor),
                get_actor=AsyncMock(return_value=self.actor),
                get_onboarding_state=AsyncMock(
                    return_value=SimpleNamespace(state="needs_dossier", pending_request_id=None)
                ),
            ),
            conversations=SimpleNamespace(get=AsyncMock(return_value=None), set=AsyncMock(), clear=AsyncMock()),
            dossiers=SimpleNamespace(get_draft=AsyncMock(return_value=None), start_import=AsyncMock()),
        )

    async def test_start_uses_trusted_sender_and_offers_dossier(self):
        await self.handlers.show_start(self.message, self.services)
        self.services.identity.ensure_user.assert_awaited_once_with(
            telegram_id=101, username="player", first_name="Player", last_name=None
        )
        self.assertIn("досье", self.message.answer.call_args.args[0].lower())
        self.assertIsNone(self.message.answer.call_args.kwargs["parse_mode"])

    async def test_blocked_account_has_no_game_menu(self):
        self.services.identity.get_onboarding_state.return_value = SimpleNamespace(
            state="blocked", pending_request_id=None
        )
        self.services.identity.ensure_user.return_value = Actor(1, True, False, frozenset())
        await self.handlers.show_start(self.message, self.services)
        self.assertIn("заблокирован", self.message.answer.call_args.args[0])
        self.services.dossiers.start_import.assert_not_awaited()

    async def test_start_formats_the_welcome_and_keeps_existing_menu_labels(self):
        self.services.identity.get_onboarding_state.return_value = SimpleNamespace(state="ready")
        await self.handlers.show_start(self.message, self.services)
        answer = self.message.answer.call_args
        self.assertTrue(answer.kwargs.get("entities"))
        labels = [button.text for row in answer.kwargs["reply_markup"].keyboard for button in row]
        self.assertIn("Мой персонаж", labels)
        self.assertIn("Мои заявки", labels)

    @patch.dict("os.environ", {"DOSSIER_EDITOR_URL": "https://example.test/dossier", "WORLD_MAP_ENABLED": "1"})
    async def test_start_builds_the_menu_for_each_access_level(self):
        self.services.identity.get_onboarding_state.return_value = SimpleNamespace(state="ready")
        status = AsyncMock()
        self.services.shinobipass = SimpleNamespace(status=status)
        basic_rows = [["Мой персонаж", "Моя деревня"], ["Карта мира"]]
        subscribed_rows = [["Личный кабинет"], *basic_rows, ["Мои заявки", "Ещё"]]
        admin_rows = [["Личный кабинет"], basic_rows[0], ["Карта мира", "Ещё"], ["Администрирование"]]
        for actor, active, expected in (
            (self.actor, False, [*basic_rows, ["Мои заявки", "Помощь"], ["🌟 SHINOBIPASS"]]),
            (self.actor, True, subscribed_rows),
            (Actor(1, False, True, frozenset()), True, admin_rows),
            (Actor(1, False, False, frozenset({1})), True, admin_rows),
        ):
            with self.subTest(actor=actor, active=active):
                self.services.identity.ensure_user.return_value = actor
                status.return_value = SimpleNamespace(active=active)
                await self.handlers.show_start(self.message, self.services)
                rows = self.message.answer.call_args.kwargs["reply_markup"].keyboard
                self.assertEqual(expected, [[button.text for button in row] for row in rows])
                status.assert_awaited_with(telegram_id=101)

    async def test_more_button_opens_help_and_shinobipass(self):
        self.message.text = "Ещё"
        await self.handlers.on_message(self.message, self.services)
        answer = self.message.answer.call_args
        self.assertIn("SHINOBIPASS", answer.args[0].partition("\n\n")[2])
        rows = answer.kwargs["reply_markup"].inline_keyboard
        self.assertEqual(["sw:help", "sw:pass", "sw:home"], [row[0].callback_data for row in rows])
        self.services.identity.get_actor.return_value = Actor(1, False, True, frozenset())
        await self.handlers.on_message(self.message, self.services)
        rows = self.message.answer.call_args.kwargs["reply_markup"].inline_keyboard
        self.assertEqual(["sw:requests:0", "sw:help", "sw:pass", "sw:home"], [row[0].callback_data for row in rows])

    async def test_main_menu_buttons_are_accompanied_by_a_navigation_hint(self):
        """Return explanatory text whenever the callback restores the chat menu."""
        query = SimpleNamespace(
            from_user=self.message.from_user, message=self.message, data="sw:home", answer=AsyncMock()
        )
        await self.handlers.on_callback(query, self.services)
        answer = self.message.answer.call_args
        self.assertTrue(answer.args[0].partition("\n\n")[2].strip())
        self.assertIsNotNone(answer.kwargs["reply_markup"])

    async def test_unrecognized_message_points_to_start_without_offering_to_upload_a_dossier(self):
        """Keep unrelated input from exposing an irrelevant onboarding action."""
        self.message.text = "Нераспознанное сообщение"
        await self.handlers.on_message(self.message, self.services)
        answer = self.message.answer.call_args
        self.assertIn("/start", answer.args[0])
        self.assertIsNone(answer.kwargs["reply_markup"])

    async def test_pending_dossier_links_to_existing_request_instead_of_new_upload(self):
        """Expose the current request while the player is waiting for a decision."""
        self.message.text = "Мой персонаж"
        self.services.character_queries = SimpleNamespace(get_current=AsyncMock(return_value=None))
        self.services.identity.get_onboarding_state.return_value = SimpleNamespace(
            state="pending", pending_request_id=17
        )
        await self.handlers.on_message(self.message, self.services)
        answer = self.message.answer.call_args
        self.assertIn("№17", answer.args[0])
        callbacks = [button.callback_data for row in answer.kwargs["reply_markup"].inline_keyboard for button in row]
        self.assertIn("sw:req:17", callbacks)
        self.assertNotIn("sw:istart", callbacks)

    @patch.dict("os.environ", {"DOSSIER_EDITOR_URL": "https://example.test/dossier"})
    async def test_player_cabinet_shortcut_rechecks_access_and_returns_the_web_app_link(self):
        status = AsyncMock(return_value=SimpleNamespace(active=True))
        self.services.shinobipass = SimpleNamespace(status=status)
        for label in ("Личный кабинет", "Кабинет игрока"):
            self.message.text = label
            await self.handlers.on_message(self.message, self.services)
            button = self.message.answer.call_args.kwargs["reply_markup"].inline_keyboard[0][0]
            self.assertEqual("https://example.test/app/player", button.web_app.url)

        status.return_value = SimpleNamespace(active=False)
        self.message.text = "Личный кабинет"
        await self.handlers.on_message(self.message, self.services)
        button = self.message.answer.call_args.kwargs["reply_markup"].inline_keyboard[0][0]
        self.assertEqual("sw:pass", button.callback_data)
        self.assertIsNone(button.web_app)

    async def test_empty_wallet_history_has_a_return_to_character(self):
        self.services.character_queries = SimpleNamespace(list_wallet_transactions=AsyncMock(return_value=[]))
        query = SimpleNamespace(
            from_user=self.message.from_user, message=self.message, data="sw:ledger:12:1", answer=AsyncMock()
        )
        await self.handlers.on_callback(query, self.services)
        answer = self.message.answer.call_args
        self.assertTrue(answer.args[0].strip().split("\n", 1)[-1].strip())
        self.assertIsNotNone(answer.kwargs["reply_markup"])
        self.assertIn(
            "sw:char:12",
            [button.callback_data for row in answer.kwargs["reply_markup"].inline_keyboard for button in row],
        )

    async def test_cancel_confirmation_offers_return_without_cancelling(self):
        self.services.requests = SimpleNamespace(
            get_request=AsyncMock(return_value=SimpleNamespace(request_id=7)), cancel_request=AsyncMock()
        )
        query = SimpleNamespace(
            from_user=self.message.from_user, message=self.message, data="sw:cancelask:7", answer=AsyncMock()
        )
        await self.handlers.on_callback(query, self.services)
        buttons = self.message.answer.call_args.kwargs["reply_markup"].inline_keyboard
        self.assertIn("sw:cancel:7", [button.callback_data for row in buttons for button in row])
        self.assertIn("sw:req:7", [button.callback_data for row in buttons for button in row])
        self.services.requests.cancel_request.assert_not_awaited()

    async def test_existing_character_menu_text_still_offers_dossier_when_empty(self):
        self.message.text = "Мой персонаж"
        self.services.character_queries = SimpleNamespace(get_current=AsyncMock(return_value=None))
        await self.handlers.on_message(self.message, self.services)
        buttons = self.message.answer.call_args.kwargs["reply_markup"].inline_keyboard
        self.assertIn("sw:istart", [button.callback_data for row in buttons for button in row])

    async def test_group_does_not_register_account_or_read_dossier(self):
        self.message.chat.type = "group"
        await self.handlers.show_start(self.message, self.services)
        self.services.identity.ensure_user.assert_not_awaited()

    async def test_malformed_callback_is_rejected_before_domain_call(self):
        query = SimpleNamespace(
            from_user=self.message.from_user, message=self.message, data="sw:approve:NaN", answer=AsyncMock()
        )
        await self.handlers.on_callback(query, self.services)
        query.answer.assert_awaited()
        self.assertTrue(query.answer.call_args.kwargs.get("show_alert"))

    async def test_stale_import_confirmation_does_not_submit(self):
        self.services.dossiers.get_draft.return_value = SimpleNamespace(draft_id=7, version=2, is_closed=False)
        self.services.dossiers.submit_import = AsyncMock()
        query = SimpleNamespace(
            from_user=self.message.from_user, message=self.message, data="sw:isubmit:7:1", answer=AsyncMock()
        )
        with self.assertRaises(ConflictError):
            await self.handlers.on_callback(query, self.services)
        self.services.dossiers.submit_import.assert_not_awaited()

    async def test_forwarded_private_keyboard_cannot_act_as_other_user(self):
        self.message.chat.id = 999
        query = SimpleNamespace(
            from_user=self.message.from_user, message=self.message, data="sw:isubmit:7:1", answer=AsyncMock()
        )
        await self.handlers.on_callback(query, self.services)
        self.services.dossiers.get_draft.assert_not_awaited()
