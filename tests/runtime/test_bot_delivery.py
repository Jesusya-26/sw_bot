"""Outbox cards preserve literal text, navigation, and bounded delivery."""

import asyncio
import importlib
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch


class BotDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_default_polling_requests_both_registered_update_types(self):
        module = importlib.import_module("sw_bot.interfaces.telegram.__main__")
        from sw_bot.config import SWBotConfig
        from sw_bot.interfaces.telegram.context import BotContext
        from sw_bot.interfaces.telegram.factory import create_dispatcher

        config = SWBotConfig.get_example()
        self.assertIsNone(config.bot.polling.allowed_updates)
        runtime = SimpleNamespace(services=Mock(), logger=SimpleNamespace(ainfo=AsyncMock()))
        dispatcher = create_dispatcher(BotContext(config=config, runtime=runtime, metrics=Mock()))
        dispatcher.start_polling = AsyncMock()
        bot = SimpleNamespace(session=SimpleNamespace(close=AsyncMock(), middleware=Mock()))

        @asynccontextmanager
        async def lifespan(*_args, **_kwargs):
            yield runtime

        async def worker(*_args):
            await asyncio.Event().wait()

        with (
            patch.object(module.SWBotConfig, "load", return_value=config),
            patch.object(module, "create_runtime", return_value=runtime),
            patch.object(module, "runtime_lifespan", lifespan),
            patch.object(module, "create_bot", return_value=bot),
            patch.object(module, "setup_metrics", return_value=Mock()),
            patch.object(module, "create_dispatcher", return_value=dispatcher),
            patch.object(module, "run_worker", worker),
        ):
            await module._run(Path("unused.yaml"))
        self.assertEqual(["callback_query", "message"], dispatcher.start_polling.call_args.kwargs["allowed_updates"])
        bot.session.middleware.assert_called_once()
        bot.session.close.assert_awaited_once()

    async def test_long_unicode_notification_fits_telegram_and_keeps_request_link(self):
        module = importlib.import_module("sw_bot.interfaces.telegram.notifications")
        bot = SimpleNamespace(send_message=AsyncMock())
        await module.make_sender(bot)(
            SimpleNamespace(telegram_id=101, request_id=5, payload={"text": "Заявка отклонена: " + "🐱" * 2040})
        )
        bot.send_message.assert_awaited_once()
        self.assertIn("text", bot.send_message.call_args.kwargs)
        delivered = bot.send_message.call_args.kwargs["text"]
        self.assertLessEqual(len(delivered.encode("utf-16-le")) // 2, 3500)
        self.assertIn("…", delivered)
        self.assertIn("в заявке", delivered)
        self.assertEqual(
            "sw:req:5", bot.send_message.call_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data
        )

    async def test_sender_formats_a_title_without_interpreting_notification_markup(self):
        module = importlib.import_module("sw_bot.interfaces.telegram.notifications")
        bot = SimpleNamespace(send_message=AsyncMock())
        sender = module.make_sender(bot)
        job = SimpleNamespace(
            telegram_id=101,
            request_id=5,
            payload={"text": "Принято <b>имя & заметки</b> 🐱"},
            event_type="request_approved",
        )
        await sender(job)
        result = bot.send_message.call_args.kwargs
        self.assertIn("text", result)
        self.assertIsNone(result["parse_mode"])
        self.assertIn("Принято <b>имя & заметки</b> 🐱", result["text"])
        self.assertTrue(any(entity.type == "bold" and entity.offset == 0 for entity in result["entities"]))
        self.assertEqual(
            "sw:req:5", bot.send_message.call_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data
        )

    async def test_empty_unknown_notification_has_a_readable_fallback_without_request_controls(self):
        module = importlib.import_module("sw_bot.interfaces.telegram.notifications")
        bot = SimpleNamespace(send_message=AsyncMock())
        await module.make_sender(bot)(
            SimpleNamespace(telegram_id=101, request_id=None, payload={"text": ""}, event_type="future_event")
        )
        result = bot.send_message.call_args.kwargs
        self.assertIn("text", result)
        self.assertTrue(result["text"].strip())
        self.assertNotIn("None", result["text"])
        self.assertIsNone(result["reply_markup"])

    async def test_access_notifications_open_the_relevant_private_destinations(self):
        module = importlib.import_module("sw_bot.interfaces.telegram.notifications")
        bot = SimpleNamespace(send_message=AsyncMock())
        sender = module.make_sender(bot)
        for event, payload, callback in (
            ("admin_granted", {"village": "Коноха"}, "sw:admin"),
            ("shinobipass_granted", {"expires_at": "2026-12-31T15:00:00+00:00"}, "sw:pass"),
            ("shinobipass_expired", {}, "sw:pass"),
            ("shinobipass_revoked", {}, "sw:pass"),
        ):
            await sender(SimpleNamespace(telegram_id=101, request_id=None, event_type=event, payload=payload))
            self.assertEqual(
                callback, bot.send_message.call_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data
            )
        with patch.dict("os.environ", {"DOSSIER_EDITOR_URL": "https://example.test/app/dossier"}):
            await sender(
                SimpleNamespace(
                    telegram_id=101,
                    request_id=None,
                    event_type="character_model_available",
                    payload={"character": "Бенико"},
                )
            )
        self.assertEqual(
            "https://example.test/app/player?view=model",
            bot.send_message.call_args.kwargs["reply_markup"].inline_keyboard[0][0].web_app.url,
        )

    async def test_stop_worker_waits_for_cancellation(self):
        module = importlib.import_module("sw_bot.interfaces.telegram.notifications")
        released = asyncio.Event()

        async def worker():
            try:
                await asyncio.Event().wait()
            finally:
                released.set()

        task = asyncio.create_task(worker())
        await asyncio.sleep(0)
        await module.stop_worker(task)
        self.assertTrue(released.is_set())

    def test_local_cli_has_explicit_superadmin_bootstrap(self):
        from click.testing import CliRunner

        from sw_bot.interfaces.telegram.__main__ import cli

        result = CliRunner().invoke(cli, ["--help"])
        self.assertEqual(0, result.exit_code, result.output)
        self.assertIn("bootstrap-superadmin", result.output)
