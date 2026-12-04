"""Request overviews identify their author and show dossier values instead of row counts."""

import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

from sw_bot.interfaces.telegram.handlers.form_review import review_card
from sw_bot.interfaces.telegram.presentation import render_import_overview, render_request
from sw_bot.modules.workflow.contracts import DecisionPreview, RequestDTO


class RequestOverviewTests(unittest.IsolatedAsyncioTestCase):
    def test_imported_profile_name_is_normalized_without_rewriting_the_snapshot(self):
        snapshot = {"profile": {"name": "КУБИ НОМИ"}, "classes": ["МАСТЕР ФУИНДЗЮЦУ"], "elements": ["ФУТОН"]}
        text = render_import_overview(snapshot)
        self.assertIn("Имя: Куби Номи", text)
        self.assertIn("Класс: Мастер Фуиндзюцу", text)
        self.assertEqual(snapshot["profile"]["name"], "КУБИ НОМИ")

    def request(self):
        return RequestDTO(
            7,
            "character_profile",
            "pending",
            1,
            None,
            2,
            created_at=datetime(2026, 10, 18, 22, 7, tzinfo=timezone.utc),
            submitter_username="player",
            submitter_display_name="Игрок",
        )

    def test_request_identifies_submitter_and_submission_time(self):
        text = render_request(self.request())
        self.assertIn("Отправитель: @player", text)
        self.assertIn("19.10.2026 01:07 МСК", text)

    async def test_review_uses_one_heading_profile_values_and_attribution(self):
        snapshot = {
            "profile": {"name": "Герой", "village": "Коноха", "rank": "Генин", "age": 16},
            "classes": ["Боец"],
            "elements": ["Футон"],
            "reputations": [{"village": "Коноха", "value": "60"}],
        }
        preview = DecisionPreview(self.request(), 2, snapshot, (), {}, {}, snapshot)
        services = SimpleNamespace(moderation=SimpleNamespace(get_review_card=AsyncMock(return_value=preview)))
        message = SimpleNamespace(answer=AsyncMock())
        await review_card(message, services, 101, 7)
        text = message.answer.call_args.args[0]
        self.assertIn("Отправитель: @player", text)
        self.assertIn("19.10.2026 01:07 МСК", text)
        self.assertIn("Класс: Боец", text)
        self.assertIn("Стихии: Футон", text)
        self.assertNotIn("Предпросмотр досье", text)
        self.assertNotIn("Репутация: 1", text)
        self.assertNotIn("Статистика миссий:", text)


if __name__ == "__main__":
    unittest.main()
