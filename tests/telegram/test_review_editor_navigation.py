"""Review corrections start from a section or the exact validation issue."""

import hashlib
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.interfaces.telegram.handlers import forms
from sw_bot.interfaces.telegram.handlers.application import on_callback
from sw_bot.interfaces.telegram.text import editing_message
from sw_bot.modules.dossiers.contracts import DossierSnapshot
from sw_bot.modules.workflow.contracts import DecisionPreview, RequestDTO


class ConversationStore:
    """Keep the same revision semantics used by persisted form callbacks."""

    state = None

    async def set(self, *, telegram_id, step, payload, expected_revision=None):
        if expected_revision is not None and expected_revision != self.state.revision:
            raise ConflictError("stale conversation")
        self.state = SimpleNamespace(
            draft_id=12, revision=(self.state.revision + 1 if self.state else 1), step=step, payload=payload
        )
        return self.state

    async def get(self, *, telegram_id):
        return self.state

    async def clear(self, *, telegram_id):
        self.state = None


def preview_fixture():
    snapshot = DossierSnapshot.from_dict(
        {
            "schema_version": 2,
            "profile": {"name": "Игрок", "village": "konoha", "rank": "genin"},
            "stats": [{"code": "chakra", "base": "60"}, {"code": "ninjutsu", "base": "3"}],
            "inventory": [
                {"key": f"item-{index}", "name": f"Предмет {index}", "quantity": "1", "equipment_slot": None}
                for index in range(30)
            ],
            "techniques": [{"name": "Вспышка", "kind": "combat", "rank": "C"}],
        }
    ).to_dict()
    issues = ("inventory.29.equipment_slot: Укажите слот экипировки.",)
    return DecisionPreview(
        RequestDTO(7, "character_profile", "pending", 1, None, 2), 3, snapshot, (), {}, {}, {}, issues
    )


class ReviewEditorNavigationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.preview = preview_fixture()
        self.store = ConversationStore()
        self.services = SimpleNamespace(
            moderation=SimpleNamespace(get_review_card=AsyncMock(return_value=self.preview)),
            conversations=self.store,
            catalogs=SimpleNamespace(
                list_references=AsyncMock(return_value=[]), search_entries=AsyncMock(return_value=[])
            ),
        )
        self.message = SimpleNamespace(answer=AsyncMock())

    def buttons(self):
        keyboard = self.message.answer.call_args.kwargs["reply_markup"].inline_keyboard
        return [button for row in keyboard for button in row]

    async def choose(self, label):
        matches = [button for button in self.buttons() if label in button.text]
        self.assertTrue(matches, f"Missing navigation: {label}")
        button = matches[0]
        _, action, *parts = button.callback_data.split(":")
        self.assertTrue(await forms.handle_form_callback(self.message, self.services, 101, action, parts))

    async def test_editor_starts_with_seven_categories_instead_of_every_leaf(self):
        await forms.handle_form_callback(self.message, self.services, 101, "redit", ["7", "0"])
        labels = [button.text for button in self.buttons()]
        self.assertEqual(len([label for label in labels if label not in {"Отменить ввод", "Назад"}]), 7)
        self.assertTrue(any("Кошелёк" in label for label in labels))
        self.assertFalse(any("Базовое значение" in label or "Предмет 29" in label for label in labels))

    async def test_inventory_has_one_button_per_entry_and_problematic_entry_first(self):
        await forms.handle_form_callback(self.message, self.services, 101, "redit", ["7", "0"])
        self.services.moderation.get_review_card.reset_mock()
        await self.choose("Кошелёк")
        self.services.moderation.get_review_card.assert_awaited_once_with(telegram_id=101, request_id=7)
        labels = [button.text for button in self.buttons()]
        self.assertIn("Предмет 29", labels[0])
        self.assertEqual(sum("Предмет 29" in label for label in labels), 1)
        self.assertLessEqual(len(labels), 11)
        await self.choose("Предмет 29")
        self.assertTrue(any("Слот экипировки" in button.text for button in self.buttons()))
        self.assertFalse(any("Предмет 0" in button.text for button in self.buttons()))

    async def test_check_button_opens_exact_problem_without_scrolling_inventory(self):
        issue = self.preview.issues[0]
        fingerprint = hashlib.sha256(issue.encode()).hexdigest()[:8]
        self.assertTrue(
            await forms.handle_form_callback(self.message, self.services, 101, "rfix", ["7", "3", "0", fingerprint])
        )
        self.assertEqual(self.store.state.payload["field"], "inventory.29.equipment_slot")
        self.assertEqual(self.store.state.payload["version"], 3)
        self.assertIn("Предмет 29", self.message.answer.call_args.args[0])

    async def test_review_starts_with_blockers_and_an_entry_to_corrections(self):
        await forms.handle_form_callback(self.message, self.services, 101, "review", ["7"])
        text = self.message.answer.call_args.args[0]
        self.assertLess(text.index("Одобрение пока недоступно"), text.index("Игрок"))
        self.assertEqual(self.buttons()[0].callback_data, "sw:rchecks:7:0")

    async def test_changed_issue_is_rejected_even_when_review_version_did_not_change(self):
        with self.assertRaises(ConflictError):
            await forms.handle_form_callback(self.message, self.services, 101, "rfix", ["7", "3", "0", "00000000"])
        self.assertIsNone(self.store.state)

    async def test_catalog_issue_goes_to_its_reference_match_dialog(self):
        issue = "techniques.0: выберите справочную запись или подтвердите новую: Вспышка."
        self.preview = replace(self.preview, issues=(issue,))
        self.services.moderation.get_review_card.return_value = self.preview
        reference = {"path": "techniques.0", "kind": "combat", "reference": "Вспышка", "resolved": False}
        self.services.catalogs.list_references.return_value = [reference]
        fingerprint = hashlib.sha256(issue.encode()).hexdigest()[:8]
        self.assertTrue(
            await forms.handle_form_callback(self.message, self.services, 101, "rfix", ["7", "3", "0", fingerprint])
        )
        self.assertEqual(self.store.state.step, "reference_match")
        self.assertEqual(
            self.store.state.payload["reference"],
            {**reference, "paths": [reference["path"]], "canonical_metadata": {}},
        )
        self.services.catalogs.search_entries.assert_awaited_once_with(
            telegram_id=101, kind="combat", query="Вспышка", limit=10
        )

    async def test_changed_review_version_rejects_persisted_category_selection(self):
        await forms.handle_form_callback(self.message, self.services, 101, "redit", ["7", "0"])
        self.services.moderation.get_review_card.return_value = replace(self.preview, version=4)
        with self.assertRaises(ConflictError):
            await self.choose("Кошелёк")

    async def test_missing_sealing_technique_opens_its_creation_without_item_search(self):
        snapshot = self.preview.snapshot
        snapshot["inventory"][0]["sealed_technique"] = {"technique": {"name": "Вспышка", "rank": "C"}}
        snapshot = DossierSnapshot.from_dict(snapshot).to_dict()
        issue = "inventory.0.sealed_technique.sealing_technique: Укажите технику, которой запечатана полезная нагрузка."
        self.services.moderation.get_review_card.return_value = replace(
            self.preview, snapshot=snapshot, issues=(issue,)
        )

        await forms.handle_form_callback(
            self.message, self.services, 101, "rfix", ["7", "3", "0", hashlib.sha256(issue.encode()).hexdigest()[:8]]
        )

        self.assertEqual(self.store.state.step, "review_sealing_operation")
        self.assertEqual(self.store.state.payload["item_index"], 0)
        self.assertIn("Название [B]", self.message.answer.call_args.args[0])

    async def test_approval_confirmation_is_a_new_message_in_chat_history(self):
        self.message.chat = SimpleNamespace(id=101, type="private")
        self.message.edit_text = AsyncMock()
        query = SimpleNamespace(
            message=self.message, from_user=SimpleNamespace(id=101), data="sw:approve:7:3", answer=AsyncMock()
        )
        self.services.identity = SimpleNamespace(get_actor=AsyncMock())
        self.services.moderation.approve_request = AsyncMock(return_value=SimpleNamespace(request_id=7))
        self.services.requests = SimpleNamespace(
            get_request=AsyncMock(return_value=replace(self.preview.request, status="approved"))
        )

        await on_callback(query, self.services)

        self.message.answer.assert_awaited_once()
        self.message.edit_text.assert_not_awaited()
        self.assertIn("одобрена", self.message.answer.call_args.args[0].casefold())
        self.assertIsNone(self.message.answer.call_args.kwargs["reply_markup"])

    async def test_modifications_are_selected_once_before_their_fields(self):
        snapshot = self.preview.snapshot
        snapshot["inventory"][0]["modifications"] = [
            {"name": f"Механизм {index}", "modification_type": "custom"} for index in range(12)
        ]
        self.services.moderation.get_review_card.return_value = replace(
            self.preview, snapshot=DossierSnapshot.from_dict(snapshot).to_dict(), issues=()
        )
        await forms.handle_form_callback(self.message, self.services, 101, "redit", ["7", "0"])
        await self.choose("Кошелёк")
        await self.choose("Предмет 0")
        await self.choose("Модификации")

        labels = [button.text for button in self.buttons()]
        self.assertEqual(sum("Механизм 0" in label for label in labels), 1)
        self.assertNotIn("Описание", labels)
        self.assertLessEqual(len(labels), 11)
        await self.choose("Механизм 0")
        self.assertTrue(any("Название" in button.text for button in self.buttons()))
        self.assertTrue(any("Описание" in button.text for button in self.buttons()))

    async def test_stats_list_has_one_button_per_stat(self):
        await forms.handle_form_callback(self.message, self.services, 101, "redit", ["7", "0"])
        await self.choose("Статы")
        self.assertEqual(sum("Чакра" == button.text for button in self.buttons()), 1)
        self.assertFalse(any("Бонус" in button.text for button in self.buttons()))
        await self.choose("Чакра")
        self.assertEqual(self.store.state.step, "review_stat")
        self.assertEqual(self.store.state.payload["stat_prefix"], "stats.0")
        self.assertIn("База: 60", self.message.answer.call_args.args[0])
        self.assertIn("Бонус: не указано", self.message.answer.call_args.args[0])

    async def test_stat_components_are_validated_together_and_saved_once(self):
        await forms.handle_form_callback(self.message, self.services, 101, "redit", ["7", "0"])
        await self.choose("Статы")
        await self.choose("Чакра")
        state = self.store.state
        self.services.moderation.save_review_draft = AsyncMock()
        self.message.text = "60; +2; —"

        self.assertTrue(await forms.handle_form_message(self.message, self.services, 101, state))

        self.services.moderation.save_review_draft.assert_awaited_once()
        saved = self.services.moderation.save_review_draft.call_args.kwargs
        self.assertEqual(saved["expected_version"], 3)
        self.assertEqual(
            saved["snapshot"]["stats"][0], {"code": "chakra", "base": "60", "bonus": "2", "temporary": None}
        )

    async def test_invalid_stat_component_does_not_save_a_partial_change(self):
        await forms.handle_form_callback(self.message, self.services, 101, "redit", ["7", "0"])
        await self.choose("Статы")
        await self.choose("Чакра")
        self.services.moderation.save_review_draft = AsyncMock()
        self.message.text = "90; ошибка; 1"

        with self.assertRaises(ApplicationValidationError):
            await forms.handle_form_message(self.message, self.services, 101, self.store.state)

        self.services.moderation.save_review_draft.assert_not_awaited()

    async def test_stat_issue_opens_the_same_combined_input(self):
        issue = "stats.0.bonus: Укажите значение."
        self.services.moderation.get_review_card.return_value = replace(self.preview, issues=(issue,))

        await forms.handle_form_callback(
            self.message, self.services, 101, "rfix", ["7", "3", "0", hashlib.sha256(issue.encode()).hexdigest()[:8]]
        )

        self.assertEqual(self.store.state.step, "review_stat")
        self.assertEqual(self.store.state.payload["stat_prefix"], "stats.0")

    async def test_stat_code_issue_opens_characteristic_identity_instead_of_value_components(self):
        issue = "stats.0.code: Укажите код характеристики."
        self.services.moderation.get_review_card.return_value = replace(self.preview, issues=(issue,))
        await forms.handle_form_callback(
            self.message, self.services, 101, "rfix", ["7", "3", "0", hashlib.sha256(issue.encode()).hexdigest()[:8]]
        )
        self.assertEqual(self.store.state.payload["field"], "stats.0.code")
        self.assertIn("chakra", self.store.state.payload["choices"])

    async def test_combined_stat_input_can_return_to_characteristic_identity(self):
        await forms.handle_form_callback(self.message, self.services, 101, "redit", ["7", "0"])
        await self.choose("Статы")
        await self.choose("Чакра")
        await self.choose("Изменить характеристику")
        self.assertEqual(self.store.state.payload["field"], "stats.0.code")

    async def test_technique_with_unknown_kind_remains_accessible_for_correction(self):
        snapshot = self.preview.snapshot
        snapshot["techniques"][0]["kind"] = None
        self.services.moderation.get_review_card.return_value = replace(self.preview, snapshot=snapshot)

        await forms.handle_form_callback(self.message, self.services, 101, "redit", ["7", "0"])
        await self.choose("Боевые техники")

        self.assertTrue(any("Вспышка" in button.text for button in self.buttons()))

    async def test_missing_technique_kind_issue_opens_classification_directly(self):
        snapshot = self.preview.snapshot
        snapshot["techniques"][0]["kind"] = None
        issue = "techniques.0.kind: Укажите вид техники."
        self.services.moderation.get_review_card.return_value = replace(
            self.preview, snapshot=snapshot, issues=(issue,)
        )
        await forms.handle_form_callback(
            self.message, self.services, 101, "rfix", ["7", "3", "0", hashlib.sha256(issue.encode()).hexdigest()[:8]]
        )
        self.assertEqual(self.store.state.payload.get("field"), "techniques.0.kind")
        self.assertIn("combat", self.store.state.payload["choices"])
        self.assertIn("social", self.store.state.payload["choices"])

    async def test_rejection_receipt_is_new_and_has_no_navigation_buttons(self):
        self.message.edit_text = AsyncMock()
        self.message.text = "Данные требуют уточнения"
        self.services.moderation.reject_request = AsyncMock()
        state = await self.store.set(telegram_id=101, step="reject_reason", payload={"request_id": 7, "version": 3})
        with editing_message(self.message):
            await forms.handle_form_message(self.message, self.services, 101, state)
        self.assertIn("отклонена", self.message.answer.call_args.args[0])
        self.assertIn("Данные требуют уточнения", self.message.answer.call_args.args[0])
        self.assertIsNone(self.message.answer.call_args.kwargs["reply_markup"])
        self.message.edit_text.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
