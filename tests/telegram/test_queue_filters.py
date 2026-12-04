"""Review filters persist independently from status and page navigation."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from sw_bot.interfaces.telegram.handlers.navigation import requests_list


class QueueFilterNavigationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.state = SimpleNamespace(
            step="review_queue",
            payload={
                "status": "pending",
                "offset": 10,
                "filters": {"village_id": 7, "submitter_user_id": 1},
                "filter_labels": {"village_id": "Коноха", "submitter_user_id": "@player"},
            },
        )
        self.services = SimpleNamespace(
            conversations=SimpleNamespace(get=AsyncMock(side_effect=lambda **kw: self.state), set=AsyncMock()),
            moderation=SimpleNamespace(
                count_review_queue=AsyncMock(return_value=13), list_review_queue=AsyncMock(return_value=[])
            ),
        )

        async def save_state(**kwargs):
            self.state = SimpleNamespace(step=kwargs["step"], payload=kwargs["payload"])
            return self.state

        self.services.conversations.set.side_effect = save_state
        self.message = SimpleNamespace(answer=AsyncMock())

    async def test_status_change_preserves_filters_and_unfiltered_active_total(self):
        await requests_list(self.message, self.services, 102, queue=True, status="approved")
        self.services.moderation.list_review_queue.assert_awaited_once_with(
            telegram_id=102,
            offset=0,
            limit=10,
            status="approved",
            sort="decided",
            village_id=7,
            submitter_user_id=1,
        )
        self.assertEqual(self.services.moderation.count_review_queue.call_args_list[0].kwargs, {"telegram_id": 102})
        text = self.message.answer.call_args.args[0]
        self.assertIn("@player", text)
        self.assertIn("Коноха", text)
        buttons = [
            button.callback_data
            for row in self.message.answer.call_args.kwargs["reply_markup"].inline_keyboard
            for button in row
        ]
        self.assertIn("sw:qfilters", buttons)
        self.assertFalse(any(value.startswith("sw:qfkind") for value in buttons))

    async def test_reset_restores_unfiltered_queue_without_losing_status(self):
        from sw_bot.interfaces.telegram.handlers.queue_filters import handle_queue_callback

        await handle_queue_callback(self.message, self.services, 102, "qfreset", [])
        self.services.moderation.list_review_queue.assert_awaited_once_with(
            telegram_id=102,
            offset=0,
            limit=10,
            status="pending",
            sort="priority",
        )
        self.assertEqual(self.services.conversations.set.call_args.kwargs["payload"]["filters"], {})

    async def test_finishing_a_review_opened_directly_from_queue_keeps_next_request_filters(self):
        from sw_bot.interfaces.telegram.handlers.form_common import finish_review_input
        from sw_bot.interfaces.telegram.handlers.queue_filters import handle_queue_callback

        async def clear_state(**_kwargs):
            self.state = None

        self.services.conversations.clear = clear_state
        await finish_review_input(self.services, 102)
        await handle_queue_callback(self.message, self.services, 102, "qnext", [])
        self.assertEqual(
            self.services.moderation.list_review_queue.call_args_list[0].kwargs,
            {"telegram_id": 102, "status": "pending", "limit": 1, "village_id": 7, "submitter_user_id": 1},
        )

    async def test_detail_back_restores_editor_snapshot_status_page_and_filters(self):
        from sw_bot.interfaces.telegram.handlers.queue_filters import handle_queue_callback

        self.state = SimpleNamespace(step="review_text", payload={"_review_queue": self.state.payload})
        await handle_queue_callback(self.message, self.services, 102, "qback", [])
        self.services.moderation.list_review_queue.assert_awaited_once_with(
            telegram_id=102,
            offset=10,
            limit=10,
            status="pending",
            sort="priority",
            village_id=7,
            submitter_user_id=1,
        )

    async def test_injected_submitter_cannot_be_selected_outside_authorized_options(self):
        from sw_bot.application.errors import ApplicationValidationError
        from sw_bot.interfaces.telegram.handlers.queue_filters import handle_queue_callback

        self.services.moderation.list_review_filter_options = AsyncMock(return_value=[{"id": 1, "label": "@player"}])
        with self.assertRaises(ApplicationValidationError):
            await handle_queue_callback(self.message, self.services, 102, "qfset", ["submitter", "0", "99"])
        self.services.conversations.set.assert_not_awaited()

    async def test_submitter_choices_are_paginated_with_back_and_submenu(self):
        from sw_bot.interfaces.telegram.handlers.queue_filters import handle_queue_callback

        self.services.moderation.list_review_filter_options = AsyncMock(
            return_value=[{"id": index, "label": f"@p{index}"} for index in range(11, 21)]
        )
        await handle_queue_callback(self.message, self.services, 102, "qfkind", ["submitter", "10"])
        buttons = [
            button.callback_data
            for row in self.message.answer.call_args.kwargs["reply_markup"].inline_keyboard
            for button in row
        ]
        self.assertIn("sw:qfkind:submitter:0", buttons)
        self.assertIn("sw:qfkind:submitter:20", buttons)
        self.assertIn("sw:qfilters", buttons)
        self.assertEqual(sum(value.startswith("sw:qfset") for value in buttons), 10)

    async def test_old_type_callback_preserves_other_filters(self):
        await requests_list(self.message, self.services, 102, queue=True, status="pending", request_type="post")
        self.services.moderation.list_review_queue.assert_awaited_once_with(
            telegram_id=102,
            offset=0,
            limit=10,
            status="pending",
            sort="priority",
            request_type="post",
            village_id=7,
            submitter_user_id=1,
        )

    async def test_queue_opens_pending_and_sort_preserves_selection(self):
        from sw_bot.interfaces.telegram.handlers.queue_filters import handle_queue_callback

        self.state = None
        await requests_list(self.message, self.services, 102, queue=True)
        self.services.moderation.list_review_queue.assert_awaited_once_with(
            telegram_id=102, offset=0, limit=10, status="pending", sort="priority"
        )
        await handle_queue_callback(self.message, self.services, 102, "qsort", [])
        self.assertIn("порядок", self.message.answer.call_args.args[0].partition("\n\n")[2])
        buttons = [
            button.callback_data
            for row in self.message.answer.call_args.kwargs["reply_markup"].inline_keyboard
            for button in row
        ]
        self.assertIn("sw:qsort:oldest", buttons)
        await handle_queue_callback(self.message, self.services, 102, "qsort", ["oldest"])
        self.services.moderation.list_review_queue.assert_awaited_with(
            telegram_id=102, offset=0, limit=10, status="pending", sort="oldest"
        )

    async def test_auto_queue_switches_between_pending_and_approved(self):
        for count, status, sort in ((2, "pending", "priority"), (0, "approved", "decided")):
            with self.subTest(status=status):
                self.state = None
                self.services.moderation.count_review_queue.side_effect = [count, 2]
                await requests_list(self.message, self.services, 102, queue=True)
                self.services.moderation.list_review_queue.assert_called_with(
                    telegram_id=102, offset=0, status=status, limit=10, sort=sort
                )
