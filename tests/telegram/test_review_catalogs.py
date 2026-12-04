"""Catalog review copy, bounded groups, and explicit batch confirmation."""

import unittest

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.interfaces.telegram.handlers import forms, review_catalogs, review_new_item
from tests.business.test_catalog_batch import CatalogFixture
from tests.telegram.test_import_flow import Message


class ReviewCatalogTests(CatalogFixture, unittest.IsolatedAsyncioTestCase):
    async def test_unknown_combat_and_social_techniques_open_editable_cards(self):
        request, card = await self.prepared()
        card.snapshot["techniques"] = [
            {"name": "Рывок", "kind": "combat"},
            {"name": "Переговоры", "kind": "social"},
        ]
        await self.services.moderation.save_review_draft(
            telegram_id=102, request_id=request.request_id, expected_version=card.version, snapshot=card.snapshot
        )
        message = Message()
        for kind, label in (("combat", "Ранг"), ("social", "Категория")):
            rows = await self.services.catalogs.list_references(telegram_id=102, request_id=request.request_id)
            ref = next(row for row in rows if row["kind"] == kind)
            await review_catalogs.reference_matches(
                message,
                self.services,
                102,
                {
                    "request_id": request.request_id,
                    "reference": ref,
                },
            )
            await review_catalogs._choice_reference_match(
                message, self.services, 102, await self.state(), {"create_new": True}
            )
            state = await self.state()
            self.assertEqual(state.step, "review_new_technique")
            await forms.CHOICE_HANDLERS[state.step](
                message, self.services, 102, state, {"action": "group", "group": "basics"}
            )
            self.assertTrue(any(label in value for value in self.labels(message)))
            state = await self.state()
            await forms.CHOICE_HANDLERS[state.step](
                message, self.services, 102, state, {"action": "group", "group": "access"}
            )
            state = await self.state()
            self.assertTrue(
                {"clan_id", "owner_character_id"}.issubset({choice.get("field") for choice in state.payload["choices"]})
            )
            self.assertNotIn("access_reviewed", {choice.get("field") for choice in state.payload["choices"]})

    async def test_ready_seal_confirmation_explains_classes_without_requesting_a_talent(self):
        from sw_bot.interfaces.telegram.handlers.review_editing import edit_field

        request, initial = await self.prepared(
            [
                {
                    "key": "tanto",
                    "name": "Танто",
                    "quantity": "1",
                    "location": "carried",
                    "sealed_technique": {
                        "technique": {"name": "Клык ветра", "rank": "B"},
                        "sealed_by": "Моеру (Нин=3)",
                    },
                }
            ]
        )
        message = Message()
        await edit_field(
            message,
            self.services,
            102,
            {
                "request_id": request.request_id,
                "version": initial.version,
                "snapshot": initial.snapshot,
            },
            "inventory.0.sealed_technique.is_artisan_prepared",
        )
        state = await self.state()
        self.assertEqual(state.step, "review_field_value")
        self.assertIn("Ремесленник и Мастер Фуиндзюцу", message.answers[-1][0])
        self.assertTrue(any(value in {"да", "Да"} for value in state.payload["choices"]))

    async def test_legacy_incomplete_item_cards_point_to_named_catalog_records(self):
        from sw_bot.interfaces.telegram.handlers.form_review import fix_review_issue
        from sw_bot.interfaces.telegram.review_checks import issue_parts, render_checks_page
        from sw_bot.interfaces.telegram.review_editor import is_catalog_issue, issue_fingerprint

        request, initial = await self.prepared(
            [
                {"key": "radio", "name": "Колонка", "quantity": "1", "location": "carried"},
                {"key": "drone", "name": "Дрон", "quantity": "1", "location": "carried"},
            ]
        )
        await self.services.moderation.save_review_draft(
            telegram_id=102,
            request_id=request.request_id,
            expected_version=initial.version,
            resolutions={
                f"inventory.{index}.name": {
                    "create_new": True,
                    "metadata": {"is_container": False, "is_wearable": False},
                }
                for index in range(2)
            },
        )
        card = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        blockers = [issue for issue in card.issues if "полную карточку" in issue]
        self.assertEqual([issue_parts(issue)[0] for issue in blockers], ["inventory.0.name", "inventory.1.name"])
        self.assertTrue(all(is_catalog_issue(issue) for issue in blockers))
        text = render_checks_page(card.snapshot, blockers, request_id=request.request_id, page=0)
        self.assertIn("Колонка", text)
        self.assertIn("Дрон", text)
        issue = blockers[1]
        message = Message()
        await fix_review_issue(
            message,
            self.services,
            102,
            [str(request.request_id), str(card.version), str(card.issues.index(issue)), issue_fingerprint(issue)],
        )
        state = await self.state()
        self.assertEqual(state.step, "reference_match")
        self.assertEqual(state.payload["reference"]["path"], "inventory.1.name")
        self.assertIn("Дрон", message.answers[-1][0])

    async def test_grouped_definition_keeps_improvements_specific_to_one_instance(self):
        request, _ = await self.prepared()
        message = Message()
        await review_catalogs.references(message, self.services, 102, request.request_id)
        state = await self.state()
        ref = next(choice for choice in state.payload["choices"] if "path" in choice)
        await review_catalogs._choice_reference(message, self.services, 102, state, ref)
        await review_catalogs._choice_reference_match(
            message, self.services, 102, await self.state(), {"create_new": True}
        )
        await review_new_item.message_new_item(
            message,
            self.services,
            102,
            await self.state(),
            "Вид: спецзаказ\nНазвание: Заказной кунай\nОписание: Стальной\nЭффект: нет\nКатегория: оружие\nВес: 1\nМожно надевать: нет\nКонтейнер: нет",
        )
        await review_new_item.choose_new_item(message, self.services, 102, await self.state(), {"edit": True})
        self.assertEqual(
            [choice["edit_index"] for choice in (await self.state()).payload["choices"] if "edit_index" in choice],
            [0, 1],
        )
        await review_new_item.choose_new_item(message, self.services, 102, await self.state(), {"edit_index": 1})
        await review_new_item.message_item_modifications(
            message, self.services, 102, await self.state(), "Модификация: другое | Гравировка | Только второй | нет"
        )
        state = await self.state()
        self.assertEqual(set(state.payload["instance_updates"]), {"1"})
        await review_new_item.choose_new_item(message, self.services, 102, state, {"keep": True})
        await review_new_item.choose_new_item(message, self.services, 102, await self.state(), {"confirm": True})
        card = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        self.assertEqual(card.snapshot["inventory"][0]["modifications"], [])
        self.assertEqual(card.snapshot["inventory"][1]["modifications"][0]["name"], "Гравировка")

    async def state(self):
        return await self.services.conversations.get(telegram_id=102)

    def labels(self, message):
        return [button.text for row in message.answers[-1][1]["reply_markup"].inline_keyboard for button in row]

    async def test_same_base_item_is_one_readable_group_with_instance_explanation(self):
        request, _ = await self.prepared()
        message = Message()
        await review_catalogs.references(message, self.services, 102, request.request_id)
        text = message.answers[-1][0]
        self.assertIn("базов", text.lower())
        self.assertIn("запечат", text.lower())
        choices = (await self.state()).payload["choices"]
        groups = [choice for choice in choices if "path" in choice]
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["paths"], ["inventory.0.name", "inventory.1.name"])
        self.assertTrue(any("Предмет" in label and "Кунай" in label and "2" in label for label in self.labels(message)))
        self.assertNotIn("inventory.", text)

    async def test_metadata_conflicts_are_separate_and_pages_have_back_and_forward(self):
        request, _ = await self.prepared(
            [{"key": f"item-{index}", "name": "Кунай", "weight": str(index + 1)} for index in range(10)]
        )
        message = Message()
        await review_catalogs.references(message, self.services, 102, request.request_id)
        self.assertEqual(len([choice for choice in (await self.state()).payload["choices"] if "path" in choice]), 8)
        item_labels = [label for label in self.labels(message) if label.startswith("Предмет")]
        self.assertEqual(len(item_labels), len(set(item_labels)))
        self.assertIn("Далее", self.labels(message))
        await review_catalogs.references(message, self.services, 102, request.request_id, 1)
        self.assertEqual(len([choice for choice in (await self.state()).payload["choices"] if "path" in choice]), 2)
        self.assertIn("Назад", self.labels(message))
        with self.assertRaises(ApplicationValidationError):
            await review_catalogs.references(message, self.services, 102, request.request_id, -1)

    async def test_existing_mapping_is_only_saved_after_named_group_preview(self):
        request, card = await self.prepared()
        message = Message()
        await review_catalogs.references(message, self.services, 102, request.request_id)
        state = await self.state()
        ref = next(choice for choice in state.payload["choices"] if "path" in choice)
        await review_catalogs._choice_reference(message, self.services, 102, state, ref)
        self.assertIn("Текущее соответствие", message.answers[-1][0])
        self.assertIn("Исходное название", message.answers[-1][0])
        self.assertTrue(any(label.startswith("Связать с: Кунай") for label in self.labels(message)))
        state = await self.state()
        value = next(choice for choice in state.payload["choices"] if choice.get("existing_id"))
        await review_catalogs._choice_reference_match(message, self.services, 102, state, value)
        self.assertEqual((await self.state()).step, "reference_confirm")
        preview = message.answers[-1][0]
        self.assertIn("Кунай (запечатан)", preview)
        self.assertIn("Кунай (крафт)", preview)
        self.assertIn("2", preview)
        current = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        self.assertEqual(current.version, card.version)
        self.assertEqual(current.resolutions, {})
        state = await self.state()
        await review_catalogs._choice_reference_confirm(message, self.services, 102, state, {"confirm": True})
        current = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        self.assertEqual(len(current.resolutions), 2)
        self.assertEqual(current.version, card.version + 1)
        self.assertEqual(current.request.status, "pending")

    async def test_new_group_has_explicit_named_preview_and_search_has_navigation(self):
        request, _ = await self.prepared()
        message = Message()
        await review_catalogs.references(message, self.services, 102, request.request_id)
        state = await self.state()
        ref = next(choice for choice in state.payload["choices"] if "path" in choice)
        await review_catalogs._choice_reference(message, self.services, 102, state, ref)
        self.assertIn("Уникальный предмет / спецзаказ", self.labels(message))
        await review_catalogs._choice_reference_match(message, self.services, 102, await self.state(), {"search": True})
        self.assertIn("Назад", self.labels(message))
        self.assertIn("Отменить ввод", self.labels(message))
        await review_catalogs._message_reference_search(message, self.services, 102, await self.state(), "Кунай")
        await review_catalogs._choice_reference_match(
            message, self.services, 102, await self.state(), {"create_new": True}
        )
        self.assertEqual((await self.state()).step, "reference_item_definition")
        self.assertIn("Вес:", message.answers[-1][0])
        self.assertIn("уникальный / спецзаказ", message.answers[-1][0])

    async def test_new_wearable_item_keeps_its_equipment_group_until_confirmation(self):
        request, _ = await self.prepared([{"key": "glasses", "name": "Необычные очки", "weight": "1"}])
        message = Message()
        await review_catalogs.references(message, self.services, 102, request.request_id)
        state = await self.state()
        ref = next(choice for choice in state.payload["choices"] if "path" in choice)
        await review_catalogs._choice_reference(message, self.services, 102, state, ref)
        await review_catalogs._choice_reference_match(
            message, self.services, 102, await self.state(), {"create_new": True}
        )
        await review_new_item.message_new_item(
            message,
            self.services,
            102,
            await self.state(),
            "Вид: уникальный\nНазвание: Необычные очки\nОписание: Защита\nЭффект: нет\nКатегория: одежда\nВес: 1\nМожно надевать: да\nГруппа: Очки\nКонтейнер: нет",
        )
        self.assertIn("Улучшения верны", self.labels(message))
        await review_new_item.choose_new_item(message, self.services, 102, await self.state(), {"keep": True})
        state = await self.state()
        self.assertEqual(state.step, "reference_item_improvements")
        self.assertEqual(state.payload["new_item_metadata"]["equipment_group"], "eyewear")
        await review_new_item.choose_new_item(message, self.services, 102, state, {"confirm": True})
        card = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        self.assertEqual(card.resolutions["inventory.0.name"]["metadata"]["equipment_group"], "eyewear")

    async def test_long_source_context_remains_one_short_screen(self):
        request, card = await self.prepared(
            [{"key": f"item-{index}", "name": "🦊" * 160, "catalog_name": "Кунай", "weight": "1"} for index in range(8)]
        )
        snapshot = card.snapshot
        snapshot["techniques"] = [
            {"kind": "combat", "name": "Длинная техника", "description": "Большое описание. " * 400}
        ]
        await self.services.moderation.save_review_draft(
            telegram_id=102,
            request_id=request.request_id,
            snapshot=snapshot,
            expected_version=card.version,
        )
        refs = await self.services.catalogs.list_references(telegram_id=102, request_id=request.request_id)
        message = Message()
        for ref in (
            next(ref for ref in refs if ref["kind"] == "combat"),
            {
                **next(ref for ref in refs if ref["kind"] == "item"),
                "paths": [f"inventory.{index}.name" for index in range(8)],
            },
        ):
            message.answers.clear()
            await review_catalogs.reference_matches(
                message,
                self.services,
                102,
                {
                    "request_id": request.request_id,
                    "reference": ref,
                },
            )
            self.assertEqual(len(message.answers), 1)
            self.assertLessEqual(len(message.answers[-1][0].encode("utf-16-le")) // 2, 3000)
