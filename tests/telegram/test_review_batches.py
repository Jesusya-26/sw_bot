"""Repeated review blockers can be corrected together without partial saves."""

import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.interfaces.telegram.handlers import forms
from sw_bot.interfaces.telegram.review_groups import issue_groups
from sw_bot.modules.dossiers.contracts import DossierSnapshot
from tests.telegram.test_review_editor_navigation import ConversationStore, preview_fixture


class ReviewBatchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        preview = preview_fixture()
        self.preview = replace(
            preview, issues=tuple(f"inventory.{index}.quantity: Укажите количество предметов." for index in range(3))
        )
        self.store = ConversationStore()
        self.services = SimpleNamespace(
            moderation=SimpleNamespace(
                get_review_card=AsyncMock(return_value=self.preview), save_review_draft=AsyncMock()
            ),
            conversations=self.store,
        )
        self.message = SimpleNamespace(answer=AsyncMock())

    def buttons(self):
        return [b for row in self.message.answer.call_args.kwargs["reply_markup"].inline_keyboard for b in row]

    async def choose(self, label):
        button = next(b for b in self.buttons() if label in b.text)
        _, action, *parts = button.callback_data.split(":")
        await forms.handle_form_callback(self.message, self.services, 101, action, parts)

    async def start(self):
        await forms.handle_form_callback(self.message, self.services, 101, "rchecks", ["7", "0"])
        await self.choose("Количество")
        await self.choose("Исправить вместе")

    async def test_grouping_uses_full_field_and_message_not_just_the_last_name(self):
        issues = self.preview.issues + (
            "inventory.3.sealed_technique.technique.name: Укажите название.",
            "inventory.4.sealing_profile.sealing_technique.name: Укажите название.",
        )
        groups = issue_groups(self.preview.snapshot, issues)
        self.assertEqual([len(group.indices) for group in groups], [3, 1, 1])

    async def test_operation_catalog_match_is_not_replaced_by_the_operation_input_form(self):
        snapshot = self.preview.snapshot
        snapshot["inventory"][0]["sealed_technique"] = {"technique": {"name": "Вспышка"}}
        snapshot = DossierSnapshot.from_dict(snapshot).to_dict()
        issues = ("inventory.0.sealed_technique.sealing_technique: выберите справочную запись или подтвердите новую.",)
        group = issue_groups(snapshot, issues)[0]
        self.assertTrue(group.catalog)
        self.assertEqual(group.title, "Справочные соответствия")
        self.assertEqual(group.correction_mode, "field")

    async def test_only_explicitly_selected_entries_change_after_confirmation(self):
        await self.start()
        self.assertEqual(self.store.state.payload["selected_paths"], [])
        await self.choose("Выбрать все")
        await self.choose("Предмет 1")
        await self.choose("Задать значение")
        self.assertEqual(self.store.state.step, "review_batch_text")
        self.message.text = "4"
        await forms.handle_form_message(self.message, self.services, 101, self.store.state)
        self.services.moderation.save_review_draft.assert_not_awaited()
        self.assertIn("Записей: 2", self.message.answer.call_args.args[0])
        await self.choose("Применить к 2")
        saved = self.services.moderation.save_review_draft.call_args.kwargs
        self.assertEqual(saved["expected_version"], 3)
        self.assertEqual([i["quantity"] for i in saved["snapshot"]["inventory"][:3]], ["4", "1", "4"])
        self.assertEqual(self.preview.snapshot["inventory"][0]["quantity"], "1")
        self.services.moderation.save_review_draft.assert_awaited_once()

    async def test_invalid_value_does_not_persist_any_changes(self):
        await self.start()
        await self.choose("Выбрать все")
        await self.choose("Задать значение")
        self.message.text = "ошибка"
        with self.assertRaises(ApplicationValidationError):
            await forms.handle_form_message(self.message, self.services, 101, self.store.state)
        self.services.moderation.save_review_draft.assert_not_awaited()

    async def test_preview_rechecks_review_version_before_saving(self):
        await self.start()
        await self.choose("Выбрать все")
        await self.choose("Задать значение")
        self.message.text = "2"
        await forms.handle_form_message(self.message, self.services, 101, self.store.state)
        self.services.moderation.get_review_card.return_value = replace(self.preview, version=4)
        with self.assertRaises(ConflictError):
            await self.choose("Применить к 3")
        self.services.moderation.save_review_draft.assert_not_awaited()

    async def test_changed_issues_invalidate_selection_even_at_the_same_version(self):
        await self.start()
        self.services.moderation.get_review_card.return_value = replace(self.preview, issues=self.preview.issues[1:])
        with self.assertRaises(ConflictError):
            await self.choose("Выбрать все")

    async def test_empty_selection_cannot_open_value_input(self):
        await self.start()
        with self.assertRaises(ApplicationValidationError):
            await self.choose("Задать значение")
        self.services.moderation.save_review_draft.assert_not_awaited()

    async def test_aggregate_modification_issue_opens_without_assuming_a_child_index(self):
        snapshot = self.preview.snapshot
        snapshot["inventory"][0]["modifications"] = [{"name": "Новая модификация"}]
        issues = ("inventory.0.modifications: Заполните название, описание и тип модификации.",)
        preview = replace(self.preview, snapshot=DossierSnapshot.from_dict(snapshot).to_dict(), issues=issues)
        self.services.moderation.get_review_card.return_value = preview
        group = issue_groups(preview.snapshot, issues)[0]
        await forms.handle_form_callback(
            self.message, self.services, 101, "rbgroup", ["7", "3", "0", group.fingerprint, "0"]
        )
        self.assertIn("Предмет 0", self.message.answer.call_args.args[0])
        self.assertTrue(any("Исправить" in button.text for button in self.buttons()))

    async def test_actual_sealing_operations_can_be_filled_together_without_changing_talent(self):
        snapshot = self.preview.snapshot
        snapshot["features"] = [{"key": "talent", "name": "Особые печати", "feature_type": "other", "is_active": True}]
        for item in snapshot["inventory"][:3]:
            item["sealing_profile"] = {"allows_techniques": True}
            item["sealed_technique"] = {"technique": {"name": "Вспышка", "rank": "C"}}
        self.preview = replace(
            self.preview,
            snapshot=DossierSnapshot.from_dict(snapshot).to_dict(),
            issues=tuple(
                f"inventory.{index}.sealed_technique.sealing_technique: Укажите технику, которой запечатана полезная нагрузка."
                for index in range(3)
            ),
        )
        self.services.moderation.get_review_card.return_value = self.preview
        # Persisted review drafts created before talent provenance have no new nullable key.
        for item in self.preview.snapshot["inventory"][:3]:
            item["sealed_technique"].pop("source_feature_key", None)
        await forms.handle_form_callback(self.message, self.services, 101, "rchecks", ["7", "0"])
        await self.choose("Запечатывающая техника")
        await self.choose("Исправить вместе")
        await self.choose("Выбрать все")
        await self.choose("Задать значение")
        self.message.text = "Запечатывание техник [B]"
        await forms.handle_form_message(self.message, self.services, 101, self.store.state)
        self.assertIn("Запечатывание техник [B]", self.message.answer.call_args.args[0])
        self.services.moderation.save_review_draft.assert_not_awaited()
        await self.choose("Применить к 3")
        snapshot = self.services.moderation.save_review_draft.call_args.kwargs["snapshot"]
        self.assertEqual(snapshot["features"][0]["feature_type"], "other")
        for item in snapshot["inventory"][:3]:
            self.assertIsNone(item["sealing_profile"]["source_feature_key"])
            self.assertIsNone(item["sealed_technique"]["source_feature_key"])
            self.assertEqual(item["sealed_technique"]["sealing_technique"]["name"], "Запечатывание техник")
            self.assertEqual(item["sealed_technique"]["sealing_technique"]["rank"], "B")
