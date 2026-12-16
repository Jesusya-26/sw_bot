"""Device approval and account state for SWAY, without external services."""

import asyncio
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from aiogram.types import Message
from fastapi import HTTPException

from sw_bot.application.errors import BlockedActorError
from sw_bot.interfaces.http.routers import sway as api
from sw_bot.interfaces.telegram.handlers import sway


class SwayTest(unittest.TestCase):
    def env(self, name, value):
        self.enterContext(patch.dict(os.environ, {name: value}))

    def patch(self, obj, name, value):
        self.enterContext(patch.object(obj, name, value))

    def test_private_approval(self):
        self.env("SWAY_INTERNAL_URL", "http://sway:8123")
        self.env("SWAY_BOT_SECRET", "test")
        message = MagicMock(spec=Message)
        message.chat = SimpleNamespace(type="private", id=7)
        message.edit_text = AsyncMock()
        message.answer = AsyncMock()
        argument = "sway_a_" + "Z" * 24
        callback = SimpleNamespace(message=message, from_user=SimpleNamespace(id=7), data=argument, answer=AsyncMock())
        services = SimpleNamespace(
            shinobipass=SimpleNamespace(content=SimpleNamespace(feature_available=AsyncMock(return_value=True))),
            identity=SimpleNamespace(get_actor=AsyncMock(return_value=SimpleNamespace(user_id=25))),
        )
        session = MagicMock()
        self.patch(sway.aiohttp, "ClientSession", session)
        post = MagicMock()
        session.return_value.__aenter__.return_value.post = post
        post.return_value.__aenter__.return_value.status = 200
        asyncio.run(sway.show_request(message, argument, services))
        assert message.answer.call_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data == argument
        post.assert_not_called()
        asyncio.run(sway.confirm(callback, services))
        assert post.call_args.kwargs["json"] == {"user_id": 25, "payload": argument[5:]}
        assert "подтверждён" in message.edit_text.call_args.args[0]
        callback.data = "sway_i_" + "A" * 24
        asyncio.run(sway.confirm(callback, services))
        assert "принято" in message.edit_text.call_args.args[0]
        services.shinobipass.content.feature_available.return_value = False
        asyncio.run(sway.confirm(callback, services))
        assert "закрыт" in message.edit_text.call_args.args[0]
        services.identity.get_actor.side_effect = BlockedActorError()
        asyncio.run(sway.confirm(callback, services))
        message.chat.id = 10
        asyncio.run(sway.confirm(callback, services))
        assert post.call_count == 2

    def test_internal_status(self):
        self.env("SWAY_BOT_SECRET", "test")
        self.patch(api.connection_manager_dep, "from_request", AsyncMock())
        operations = MagicMock()
        self.patch(api, "OperationFactory", operations)
        account = api.Account(user_id=25)
        with self.assertRaises(HTTPException) as exc:
            asyncio.run(api.account_status(None, account, "wrong"))
        assert exc.exception.status_code == 403
        operation = operations.return_value.by_user_id.return_value.__aenter__.return_value
        operation.actor.is_superadmin = True
        assert asyncio.run(api.account_status(None, account, "test")) == {"active": True}
        operation.actor.is_superadmin = False
        operation.connection.execute = AsyncMock(return_value=MagicMock())
        operation.connection.execute.return_value.mappings.return_value.one_or_none.return_value = None
        assert asyncio.run(api.account_status(None, account, "test")) == {"active": False}
        operations.return_value.by_user_id.return_value.__aenter__.side_effect = BlockedActorError()
        assert asyncio.run(api.account_status(None, account, "test")) == {"active": False}
