"""Decision receipts remain in chat while navigation continues to edit its own screen."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from sw_bot.interfaces.telegram import text


class NavigationHistoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_receipt_is_sent_without_overwriting_the_navigation_screen(self):
        message = SimpleNamespace(answer=AsyncMock(), edit_text=AsyncMock())
        with text.editing_message(message):
            with text.new_messages():
                await text.send_text(message, "Заявка №7 одобрена")
            await text.send_text(message, "Следующая страница")
        self.assertEqual(message.answer.call_args.args[0], "Заявка №7 одобрена")
        self.assertEqual(message.edit_text.call_args.args[0], "Следующая страница")


if __name__ == "__main__":
    unittest.main()
