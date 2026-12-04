"""Diagnostic commands require a current, unblocked superadministrator identity."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import sqlalchemy as sa

from sw_bot.application.errors import BlockedActorError, UnknownActorError
from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.interfaces.telegram.handlers import system
from sw_bot.modules.identity.service import IdentityService
from tests.business.storage import SqlManager


class DiagnosticCommandTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.services = SimpleNamespace(identity=IdentityService(OperationFactory(self.manager)))
        self.message = SimpleNamespace(
            from_user=SimpleNamespace(id=101), chat=SimpleNamespace(type="private"), text="/ping", answer=AsyncMock()
        )
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.TelegramUser),
                [
                    dict(user_id=1, telegram_id=101, is_superadmin=False, is_blocked=False),
                    dict(user_id=2, telegram_id=102, is_superadmin=False, is_blocked=False),
                    dict(user_id=3, telegram_id=103, is_superadmin=True, is_blocked=False),
                    dict(user_id=4, telegram_id=104, is_superadmin=True, is_blocked=True),
                ],
            )
            connection.execute(sa.insert(db.Village).values(village_id=7, code="leaf", name="Leaf"))
            connection.execute(sa.insert(db.VillageAdmin).values(user_id=2, village_id=7))

    async def invoke(self, name):
        handler = next(item for item in system.create_router().message.handlers if item.callback.__name__ == name)
        await handler.call(self.message, services=self.services, connection_manager=self.manager)

    async def test_player_and_village_admin_cannot_use_diagnostic_commands(self):
        with patch.object(system.system_logic, "ping_db", new_callable=AsyncMock) as probe:
            for telegram_id in (101, 102):
                for name in ("ping", "ping_db"):
                    with self.subTest(user=telegram_id, command=name):
                        self.message.from_user.id = telegram_id
                        self.message.answer.reset_mock()
                        await self.invoke(name)
                        self.message.answer.assert_awaited_once()
                        answer = self.message.answer.call_args.kwargs
                        self.assertIn("только суперадминистратору", self.message.answer.call_args.args[0])
                        self.assertIsNone(answer["parse_mode"])
            probe.assert_not_awaited()

    async def test_superadmin_gets_diagnostics_and_readonly_is_forwarded(self):
        self.message.from_user.id = 103
        await self.invoke("ping")
        self.message.answer.assert_awaited_once()
        answer = self.message.answer.call_args.kwargs
        self.assertIn("Бот работает", self.message.answer.call_args.args[0])
        self.assertTrue(any(entity.type == "bold" for entity in answer["entities"]))
        with patch.object(system.system_logic, "ping_db", new_callable=AsyncMock, return_value=True) as probe:
            for text, readonly in (("/ping_db", False), ("/ping_db readonly", True)):
                with self.subTest(text=text):
                    self.message.text = text
                    self.message.answer.reset_mock()
                    await self.invoke("ping_db")
                    probe.assert_awaited_with(self.manager, readonly)
                    self.message.answer.assert_awaited_once()
                    answer = self.message.answer.call_args.kwargs
                    self.assertIn("Подключение установлено", self.message.answer.call_args.args[0])
                    self.assertIsNone(answer["parse_mode"])

    async def test_revoked_superadmin_rights_take_effect_on_the_next_command(self):
        self.message.from_user.id = 103
        await self.invoke("ping")
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.TelegramUser).where(db.TelegramUser.user_id == 3).values(is_superadmin=False)
            )
        self.message.answer.reset_mock()
        await self.invoke("ping")
        self.message.answer.assert_awaited_once()
        self.assertIn("только суперадминистратору", self.message.answer.call_args.args[0])

    async def test_unsuccessful_database_probe_has_a_readable_failure_card(self):
        self.message.from_user.id = 103
        with patch.object(system.system_logic, "ping_db", new_callable=AsyncMock, return_value=False):
            await self.invoke("ping_db")
        result = self.message.answer.call_args.kwargs
        self.assertIn("Не удалось подключиться", self.message.answer.call_args.args[0])
        self.assertIsNone(result["parse_mode"])

    async def test_blocked_or_unknown_users_do_not_reach_database_diagnostics(self):
        with patch.object(system.system_logic, "ping_db", new_callable=AsyncMock) as probe:
            for telegram_id, expected in ((104, BlockedActorError), (999, UnknownActorError)):
                for name in ("ping", "ping_db"):
                    with self.subTest(user=telegram_id, command=name), self.assertRaises(expected):
                        self.message.from_user.id = telegram_id
                        await self.invoke(name)
            probe.assert_not_awaited()

    async def test_group_and_anonymous_updates_do_not_load_an_identity(self):
        identity = self.services.identity.get_actor
        with (
            patch.object(self.services.identity, "get_actor", wraps=identity) as lookup,
            patch.object(system.system_logic, "ping_db", new_callable=AsyncMock, return_value=True) as probe,
        ):
            for chat_type, sender in (("group", SimpleNamespace(id=103)), ("private", None)):
                for name in ("ping", "ping_db"):
                    with self.subTest(chat=chat_type, command=name):
                        self.message.chat.type, self.message.from_user = chat_type, sender
                        await self.invoke(name)
            lookup.assert_not_called()
            probe.assert_not_awaited()
