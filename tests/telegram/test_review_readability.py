"""Review cards remain compact while full checks stay available separately."""

import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

from sw_bot.interfaces.telegram.handlers import form_review
from sw_bot.interfaces.telegram.review_groups import issue_groups
from sw_bot.modules.dossiers.contracts import DossierSnapshot
from sw_bot.modules.workflow.contracts import DecisionPreview, RequestDTO


def review_fixture(*, imported=True):
    snapshot = (
        DossierSnapshot.from_dict(
            {
                "profile": {"name": "Тестовый персонаж", "village": "konoha", "rank": "genin"},
                "inventory": [
                    {"key": "item", "name": "Кунай", "quantity": "1", "description": "ДЛИННОЕ ОПИСАНИЕ " * 2000}
                ],
            }
        ).to_dict()
        if imported
        else {"name": "После", "age": 17}
    )
    issues = tuple(
        f"inventory.0.name: выберите справочную запись или подтвердите новую: Запись {index}." for index in range(24)
    )
    return DecisionPreview(
        RequestDTO(7, "character_profile", "pending", 1, None, 2),
        3,
        snapshot,
        (),
        {},
        {} if imported else {"name": "До", "age": 16},
        snapshot,
        issues,
    )


class ReviewReadabilityTests(unittest.IsolatedAsyncioTestCase):
    async def test_decided_import_review_keeps_access_to_dossier_sections(self):
        preview = review_fixture()
        preview = replace(preview, request=replace(preview.request, status="approved"))
        services = SimpleNamespace(moderation=SimpleNamespace(get_review_card=AsyncMock(return_value=preview)))
        message = SimpleNamespace(answer=AsyncMock())

        await form_review.review_card(message, services, 101, 7)

        buttons = message.answer.call_args.kwargs["reply_markup"].inline_keyboard
        callbacks = [button.callback_data for row in buttons for button in row]
        self.assertIn("sw:rvview:7", callbacks)
        self.assertIn("sw:req:7", callbacks)
        self.assertFalse(any(value.startswith(("sw:approve:", "sw:reject:", "sw:redit:")) for value in callbacks))

    async def test_import_review_is_one_overview_without_raw_after_snapshot(self):
        preview = review_fixture()
        services = SimpleNamespace(moderation=SimpleNamespace(get_review_card=AsyncMock(return_value=preview)))
        message = SimpleNamespace(answer=AsyncMock())

        await form_review.review_card(message, services, 101, 7)

        self.assertEqual(message.answer.await_count, 1)
        text = message.answer.call_args.args[0]
        self.assertNotIn("ДЛИННОЕ ОПИСАНИЕ", text)
        self.assertNotIn("После:", text)
        self.assertNotIn("inventory.0", text)
        self.assertIn("24", text)
        buttons = message.answer.call_args.kwargs["reply_markup"].inline_keyboard
        callbacks = [button.callback_data for row in buttons for button in row]
        self.assertIn("sw:rvview:7", callbacks)
        self.assertIn("sw:rchecks:7:0", callbacks)
        self.assertFalse(any(value.startswith("sw:approve:") for value in callbacks))

    async def test_regular_profile_review_keeps_before_and_after(self):
        preview = review_fixture(imported=False)
        services = SimpleNamespace(moderation=SimpleNamespace(get_review_card=AsyncMock(return_value=preview)))
        message = SimpleNamespace(answer=AsyncMock())

        await form_review.review_card(message, services, 101, 7)

        text = message.answer.call_args.args[0]
        self.assertIn("До:", text)
        self.assertIn("После:", text)
        self.assertIn("16", text)
        self.assertIn("17", text)

    async def test_all_check_pages_are_readable_and_reachable_without_writes(self):
        preview = review_fixture()
        snapshot = preview.snapshot
        snapshot["inventory"] = [
            {**snapshot["inventory"][0], "key": f"item-{index}", "name": f"Предмет {index}"} for index in range(24)
        ]
        issues = tuple(f"inventory.{index}.quantity: Укажите количество предметов." for index in range(24))
        preview = replace(preview, snapshot=snapshot, issues=issues)
        group = issue_groups(snapshot, issues)[0]
        services = SimpleNamespace(moderation=SimpleNamespace(get_review_card=AsyncMock(return_value=preview)))
        message = SimpleNamespace(answer=AsyncMock())
        seen = ""
        for page in range(4):
            self.assertTrue(
                await form_review.handle_review_callback(
                    message, services, 101, "rbgroup", ["7", "3", "0", group.fingerprint, str(page)]
                )
            )
            text = message.answer.call_args.args[0]
            self.assertNotIn("inventory.0", text)
            self.assertIn("Укажите количество предметов.", text)
            seen += text
        for index in range(24):
            self.assertIn(f"Предмет {index}\n", seen)
        self.assertEqual(services.moderation.get_review_card.await_count, 4)


if __name__ == "__main__":
    unittest.main()
