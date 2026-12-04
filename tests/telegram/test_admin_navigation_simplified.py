"""Admin menus separate queue status and active-character filters."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from sw_bot.application.identity import Actor
from sw_bot.interfaces.telegram.handlers import navigation
from sw_bot.interfaces.telegram.handlers.form_administration import (
    _message_character_search,
    handle_administration_callback,
)
from sw_bot.interfaces.telegram.handlers.forms import handle_form_message
from sw_bot.modules.workflow.contracts import RequestDTO
from tests.telegram.test_review_editor_navigation import ConversationStore


def buttons(message):
    return {
        button.text: button.callback_data
        for row in message.answer.call_args.kwargs["reply_markup"].inline_keyboard
        for button in row
    }


class SimplifiedAdminNavigationTests(unittest.IsolatedAsyncioTestCase):
    async def test_queue_has_three_statuses_total_and_contextual_back(self):
        request = RequestDTO(1, "post", "pending", 1, 11, 7)
        services = SimpleNamespace(
            moderation=SimpleNamespace(
                list_review_queue=AsyncMock(return_value=[request] * 10),
                count_review_queue=AsyncMock(return_value=24),
            ),
            conversations=ConversationStore(),
        )
        message = SimpleNamespace(answer=AsyncMock())
        await navigation.requests_list(message, services, 102, offset=10, queue=True, status="approved")
        self.assertIn("Активных заявок: 24", message.answer.call_args.args[0])
        controls = buttons(message)
        self.assertEqual(
            {name for name in controls if name in {"Текущие", "Принятые", "Отклонённые"}},
            {"Текущие", "Принятые", "Отклонённые"},
        )
        self.assertFalse(any(name in controls for name in ("Досье / профиль", "Посты", "Изменения")))
        self.assertEqual(controls["К администрированию"], "sw:admin")
        self.assertEqual(controls["Далее"], "sw:queue:20:approved:all")
        self.assertEqual(
            [call.kwargs for call in services.moderation.count_review_queue.call_args_list],
            [{"telegram_id": 102}, {"telegram_id": 102, "status": "approved"}],
        )

    async def test_character_list_retains_search_and_filter_through_paging(self):
        services = SimpleNamespace(
            character_queries=SimpleNamespace(
                list_visible=AsyncMock(
                    return_value=[
                        SimpleNamespace(
                            character_id=i,
                            name=f"Куби {i}",
                            rank_name="Чунин",
                            can_open_dossier=i != 2,
                            profile_url="tg://user?id=222",
                        )
                        for i in range(1, 11)
                    ]
                )
            ),
            identity=SimpleNamespace(get_actor=AsyncMock(return_value=Actor(2, False, False, frozenset({7})))),
            conversations=ConversationStore(),
        )
        message = SimpleNamespace(answer=AsyncMock())
        await navigation.character_list(message, services, 102, archived=True, search="Куби")
        self.assertEqual(buttons(message)["Куби 1 · Чунин"], "sw:char:1")
        self.assertIn("Куби 2 · Чунин", buttons(message))
        self.assertEqual(buttons(message)["Далее"], "sw:chars:10:1")
        self.assertEqual(buttons(message)["К администрированию"], "sw:admin")
        self.assertIn("Активные", buttons(message))
        self.assertIn("Неактивные", buttons(message))
        await navigation.character_list(message, services, 102, cursor=10, archived=True)
        self.assertEqual(services.character_queries.list_visible.call_args.kwargs["search"], "Куби")
        self.assertEqual(services.character_queries.list_visible.call_args.kwargs["archived"], True)
        self.assertEqual(services.conversations.state.step, "character_browser")

    async def test_admin_menu_has_one_character_entry(self):
        services = SimpleNamespace(
            identity=SimpleNamespace(get_actor=AsyncMock(return_value=Actor(2, False, False, frozenset({7})))),
            conversations=ConversationStore(),
        )
        message = SimpleNamespace(answer=AsyncMock())
        await navigation.show_admin(message, services, 102)
        controls = buttons(message)
        self.assertIn("Персонажи", controls)
        self.assertNotIn("Архив персонажей", controls)

    async def test_search_keeps_archived_filter_and_back_keeps_previous_term(self):
        services = SimpleNamespace(
            character_queries=SimpleNamespace(list_visible=AsyncMock(return_value=[])),
            identity=SimpleNamespace(get_actor=AsyncMock(return_value=Actor(2, False, False, frozenset({7})))),
            conversations=ConversationStore(),
        )
        message = SimpleNamespace(answer=AsyncMock(), text="Следующее сообщение")
        await navigation.character_list(message, services, 102, archived=True, search="Куби")
        await handle_administration_callback(message, services, 102, "searchchars", ["1"])
        self.assertEqual(buttons(message)["К списку персонажей"], "sw:chars:0:1")
        await navigation.character_list(message, services, 102, archived=True)
        self.assertEqual(services.character_queries.list_visible.call_args.kwargs["search"], "Куби")
        await handle_administration_callback(message, services, 102, "searchchars", ["1"])
        await _message_character_search(message, services, 102, services.conversations.state, "Нори")
        self.assertEqual(services.character_queries.list_visible.call_args.kwargs["search"], "Нори")
        self.assertTrue(services.character_queries.list_visible.call_args.kwargs["archived"])
        self.assertFalse(await handle_form_message(message, services, 102, services.conversations.state))
        await navigation.show_admin(message, services, 102)
        self.assertIsNone(services.conversations.state)

    async def test_admin_navigation_preserves_unrelated_drafts(self):
        store = ConversationStore()
        await store.set(telegram_id=102, step="post_url", payload={"character_id": 12})
        services = SimpleNamespace(
            identity=SimpleNamespace(get_actor=AsyncMock(return_value=Actor(2, False, False, frozenset({7})))),
            conversations=store,
        )
        await navigation.show_admin(SimpleNamespace(answer=AsyncMock()), services, 102)
        self.assertEqual(store.state.step, "post_url")
