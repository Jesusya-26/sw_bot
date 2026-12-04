"""Item enchantment corrections explain the game rule before editing a review draft."""

import hashlib
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

from sw_bot.application.errors import ConflictError
from sw_bot.interfaces.telegram.dossier_view import render_dossier_category
from sw_bot.interfaces.telegram.handlers import forms
from sw_bot.modules.dossiers.contracts import DossierSnapshot
from tests.telegram.test_review_editor_navigation import ConversationStore, preview_fixture


class ItemTechniqueResolutionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        preview = preview_fixture()
        snapshot = preview.snapshot
        snapshot["features"] = [
            {"key": "talent", "name": "Особые печати", "feature_type": "unique_talent", "is_active": True}
        ]
        snapshot["inventory"][0].update(
            name="Катана",
            sealing_profile={"allows_techniques": True},
            sealed_technique={"technique": {"name": "Вспышка", "rank": "C"}, "sealed_by": "Игрок"},
        )
        snapshot = DossierSnapshot.from_dict(snapshot).to_dict()
        self.issue = (
            "inventory.0.sealed_technique.sealing_technique: Укажите технику, которой запечатана полезная нагрузка."
        )
        self.preview = replace(preview, snapshot=snapshot, issues=(self.issue,))
        self.store = ConversationStore()
        self.services = SimpleNamespace(
            conversations=self.store,
            moderation=SimpleNamespace(
                get_review_card=AsyncMock(return_value=self.preview), save_review_draft=AsyncMock()
            ),
        )
        self.message = SimpleNamespace(answer=AsyncMock())

    async def choose(self, label):
        buttons = [b for row in self.message.answer.call_args.kwargs["reply_markup"].inline_keyboard for b in row]
        button = next(b for b in buttons if label in b.text)
        _, action, *parts = button.callback_data.split(":")
        await forms.handle_form_callback(self.message, self.services, 101, action, parts)

    async def open_issue(self):
        await forms.handle_form_callback(
            self.message,
            self.services,
            101,
            "rfix",
            ["7", "3", "0", hashlib.sha256(self.issue.encode()).hexdigest()[:8]],
        )

    async def test_talent_does_not_replace_the_actual_sealing_operation(self):
        item = self.preview.snapshot["inventory"][0]
        item["sealing_profile"]["source_feature_key"] = "talent"
        item["sealed_technique"]["source_feature_key"] = "talent"
        await self.open_issue()
        self.assertEqual(self.store.state.step, "review_sealing_operation")
        self.assertIn("не заменяет", self.message.answer.call_args.args[0])
        self.message.text = "Особая запечатывающая техника [B]"
        await forms.handle_form_message(self.message, self.services, 101, self.store.state)
        self.services.moderation.save_review_draft.assert_not_awaited()
        await self.choose("Подтвердить")
        saved = self.services.moderation.save_review_draft.call_args.kwargs["snapshot"]["inventory"][0]
        self.assertEqual(saved["sealed_technique"]["source_feature_key"], "talent")
        self.assertEqual(saved["sealing_profile"]["source_feature_key"], "talent")
        self.assertEqual(saved["sealed_technique"]["sealing_technique"]["name"], "Особая запечатывающая техника")
        self.assertEqual(saved["sealed_technique"]["sealing_technique"]["rank"], "B")

    async def test_conflict_requires_explicit_choice_and_preserves_unrelated_modifications(self):
        self.issue = "inventory.0.sealed_technique: Нельзя совместить ремесленную и запечатанную технику."
        snapshot = self.preview.snapshot
        snapshot["inventory"][0]["modifications"] = [
            {"name": "Броня", "modification_type": "craft"},
            {"name": "Вспышка [C]", "modification_type": "seal"},
            {"name": "Взрывная печать", "modification_type": "seal"},
        ]
        self.services.moderation.get_review_card.return_value = replace(
            self.preview, snapshot=DossierSnapshot.from_dict(snapshot).to_dict(), issues=(self.issue,)
        )
        await self.open_issue()
        self.assertIn("половина", self.message.answer.call_args.args[0])
        await self.choose("Оставить ремесленную")
        self.services.moderation.save_review_draft.assert_not_awaited()
        await self.choose("Подтвердить")
        item = self.services.moderation.save_review_draft.call_args.kwargs["snapshot"]["inventory"][0]
        self.assertIsNone(item["sealed_technique"])
        self.assertEqual([m["name"] for m in item["modifications"]], ["Броня", "Взрывная печать"])

    async def test_old_talent_only_confirmation_cannot_apply_after_the_rule_correction(self):
        state = await self.store.set(
            telegram_id=101,
            step="review_item_resolution",
            payload={
                "request_id": 7,
                "version": 3,
                "snapshot": self.preview.snapshot,
                "item_index": 0,
                "resolution": {"talent": "talent"},
            },
        )
        with self.assertRaises(ConflictError):
            await forms.form_choice(self.message, self.services, 101, state, {"confirm": True})
        self.services.moderation.save_review_draft.assert_not_awaited()

    async def test_inventory_displays_permanent_half_strength_and_one_use(self):
        text = render_dossier_category(
            "equipment",
            {
                "inventory": [
                    {
                        "name": "Катана",
                        "quantity": "1",
                        "location": "carried",
                        "modifications": [{"name": "Вспышка", "modification_type": "craft"}],
                    },
                    self.preview.snapshot["inventory"][0],
                ]
            },
        )
        self.assertIn("постоянно, ½ силы", text)
        self.assertIn("одно применение", text)
