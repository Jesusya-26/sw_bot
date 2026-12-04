"""Multiline changes stay reviewable, persistent, and atomic in the player journey."""

import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import sqlalchemy as sa
from sqlalchemy.sql.functions import count as sql_count

from sw_bot.application.errors import ConflictError
from sw_bot.bootstrap.services import create_services
from sw_bot.database import models as db
from sw_bot.interfaces.telegram.handlers import forms
from tests.business import test_workflow as fixture
from tests.business.documents import MemoryDocumentStore


class BatchChangeJourneyTests(unittest.IsolatedAsyncioTestCase):
    # The shared fixture injects this adapter through its setUp method.
    manager: object

    def setUp(self):
        fixture.WorkflowTests.setUp(self)
        self.documents = MemoryDocumentStore()
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.TelegramUser).where(db.TelegramUser.telegram_id == 103).values(is_superadmin=True)
            )
            connection.execute(sa.insert(db.CharacterWallet).values(character_id=11, balance_ryo=0))
            for identifier, name in [(71, "Аэродинамический сюрикен"), (72, "Кунай")]:
                connection.execute(
                    sa.insert(db.ItemTemplate).values(
                        item_template_id=identifier,
                        code=f"batch-{identifier}",
                        name=name,
                        weight=1,
                        is_stackable=True,
                        is_container=False,
                        projectiles_per_unit=1,
                    )
                )
            connection.execute(
                sa.insert(db.InventoryItem).values(
                    inventory_item_id=81, character_id=11, item_template_id=72, quantity=10, location="carried"
                )
            )
        self.services = create_services(self.manager, documents=self.documents)
        self.message = SimpleNamespace(answer=AsyncMock())

    def button(self, label):
        buttons = [b for row in self.message.answer.call_args.kwargs["reply_markup"].inline_keyboard for b in row]
        found = next((b for b in buttons if b.text == label), None)
        self.assertIsNotNone(found, f"Нет кнопки {label}")
        return found

    async def click(self, label):
        _, action, *parts = self.button(label).callback_data.split(":")
        await forms.handle_form_callback(self.message, self.services, 101, action, parts)

    async def enter(self, text):
        state = await self.services.conversations.get(telegram_id=101)
        self.message.text = text
        self.assertTrue(await forms.handle_form_message(self.message, self.services, 101, state))

    async def open(self):
        await forms.handle_form_callback(self.message, self.services, 101, "changes", ["11"])

    async def test_valid_message_goes_straight_to_summary_and_submits_without_a_post_prompt(self):
        await self.open()
        await self.enter("Добавить Аэродинамический сюрикен 5")
        self.assertIn("Аэродинамический сюрикен", self.message.answer.call_args.args[0])
        self.assertEqual(await self.services.requests.list_my_requests(telegram_id=101), [])
        await self.enter("Награда за отыгрыш")
        await self.click("Отправить заявку")

        (request,) = await self.services.requests.list_my_requests(telegram_id=101)
        self.assertEqual(request.status, "pending")
        self.assertIsNone(request.payload["basis_post_id"])
        self.assertEqual(len(request.payload["effects"]), 1)

    async def test_opening_changes_accepts_text_immediately_and_help_keeps_the_draft(self):
        await self.open()
        state = await self.services.conversations.get(telegram_id=101)
        self.assertEqual(state.step, "batch_text")
        self.assertEqual(state.payload["batch_category"], "mixed")
        await self.enter("Добавить Аэродинамический сюрикен 5")
        await self.click("Добавить ещё текстом")
        await self.click("Помощь")
        for heading in ["Снаряжение:", "Боевые техники:", "Социальные техники:", "Статы:"]:
            self.assertIn(heading, self.message.answer.call_args.args[0])
        await self.click("Назад к вводу")
        state = await self.services.conversations.get(telegram_id=101)
        self.assertEqual(len(state.payload["effects"]), 1)
        self.assertEqual(state.step, "batch_text")

    async def test_single_message_can_mix_inventory_techniques_and_stats(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.StatType).values(
                    stat_type_id=1, code="agility", name="Ловкость", kind="talent", sort_order=1
                )
            )
            connection.execute(
                sa.insert(db.CharacterStat).values(
                    character_id=11, stat_type_id=1, base_value=60, bonus_value=0, temporary_value=0
                )
            )
            connection.execute(
                sa.insert(db.CombatTechnique).values(
                    combat_technique_id=1, name="Нити чакры", rank="E", access_reviewed=True
                )
            )
            connection.execute(sa.insert(db.SocialTechnique).values(social_technique_id=1, name="Уборка"))
        await self.open()
        await self.enter(
            "Снаряжение:\nДобавить Аэродинамический сюрикен 5\nСтаты:\nЛовкость +5\nБоевые техники:\nДобавить Нити чакры [E]\nСоциальные техники:\nДобавить Уборка"
        )
        state = await self.services.conversations.get(telegram_id=101)
        self.assertEqual(state.step, "adjust_reason")
        self.assertEqual(
            [effect["kind"] for effect in state.payload["effects"]],
            ["inventory", "stat", "technique", "technique"],
        )
        await self.enter("Изменения по итогам отыгрыша")
        await self.click("Отправить заявку")
        requests = await self.services.requests.list_my_requests(telegram_id=101)
        self.assertEqual(len(requests), 1)
        await self.services.moderation.approve_request(telegram_id=103, request_id=requests[0].request_id)
        with self.manager.engine.connect() as connection:
            self.assertEqual(connection.execute(sa.select(db.CharacterStat.base_value)).scalar_one(), Decimal(65))
            self.assertEqual(
                connection.execute(sa.select(sql_count()).select_from(db.CharacterCombatTechnique)).scalar_one(), 1
            )
            self.assertEqual(
                connection.execute(sa.select(sql_count()).select_from(db.CharacterSocialTechnique)).scalar_one(), 1
            )

    async def test_button_forms_return_to_the_same_message_draft(self):
        await self.open()
        await self.enter("Добавить Аэродинамический сюрикен 5")
        await self.click("Заполнить по кнопкам")
        self.button("Рё и репутация")
        await self.click("Назад к вводу")
        state = await self.services.conversations.get(telegram_id=101)
        self.assertEqual(state.step, "batch_text")
        self.assertEqual(len(state.payload["effects"]), 1)

    async def test_return_from_help_invalidates_old_submission_button(self):
        await self.open()
        await self.enter("Добавить Аэродинамический сюрикен 5")
        await self.enter("Причина")
        old = self.button("Отправить заявку").callback_data
        await self.click("Добавить ещё текстом")
        await self.click("Помощь")
        await self.click("Назад к вводу")
        _, action, *parts = old.split(":")
        with self.assertRaises(ConflictError):
            await forms.handle_form_callback(self.message, self.services, 101, action, parts)
        state = await self.services.conversations.get(telegram_id=101)
        self.assertEqual(len(state.payload["effects"]), 1)

    async def test_reopening_changes_after_leaving_preserves_the_original_draft(self):
        await self.open()
        await self.enter("Добавить Аэродинамический сюрикен 5")
        await self.click("Добавить ещё текстом")
        await self.click("Назад")
        self.services = create_services(self.manager, documents=self.documents)
        await self.open()
        state = await self.services.conversations.get(telegram_id=101)
        self.assertEqual(len(state.payload["effects"]), 1)

    async def test_hints_show_named_commands_and_optional_location(self):
        await self.open()
        await self.click("Помощь")
        text = self.message.answer.call_args.args[0]
        self.assertIn("Добавить", text)
        self.assertIn("Удалить", text)
        self.assertIn("|", text)
        self.assertIn("30", text)

    async def test_valid_batch_is_not_applied_until_a_single_request_is_approved(self):
        await self.open()
        await self.enter("Добавить Аэродинамический сюрикен 5\nУдалить Кунай 2 | с собой")
        state = await self.services.conversations.get(telegram_id=101)
        self.assertEqual(state.step, "adjust_reason")
        self.assertEqual(len(state.payload["effects"]), 2)
        self.assertEqual(await self.services.requests.list_my_requests(telegram_id=101), [])
        await self.enter("Получено снаряжение по итогам отыгрыша")
        await self.click("Отправить заявку")
        requests = await self.services.requests.list_my_requests(telegram_id=101)
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0].status, "pending")
        with self.manager.engine.connect() as connection:
            self.assertEqual(connection.execute(sa.select(sa.func.sum(db.InventoryItem.quantity))).scalar_one(), 10)
        await self.services.moderation.approve_request(telegram_id=103, request_id=requests[0].request_id)
        with self.manager.engine.connect() as connection:
            amounts = dict(
                connection.execute(
                    sa.select(db.InventoryItem.item_template_id, sa.func.sum(db.InventoryItem.quantity))
                    .where(db.InventoryItem.retired_at.is_(None))
                    .group_by(db.InventoryItem.item_template_id)
                ).all()
            )
        self.assertEqual(amounts[71], Decimal(5))
        self.assertEqual(amounts[72], Decimal(8))

    async def test_invalid_line_keeps_existing_draft_without_accepting_valid_prefix(self):
        await self.open()
        state = await self.services.conversations.get(telegram_id=101)
        previous = {"kind": "wallet", "character_id": 11, "amount_ryo": 7}
        await self.services.conversations.set(
            telegram_id=101,
            step=state.step,
            payload={**state.payload, "effects": [previous]},
            expected_revision=state.revision,
        )
        await self.enter("Добавить Аэродинамический сюрикен 5\nЭто не команда")
        state = await self.services.conversations.get(telegram_id=101)
        self.assertEqual(state.step, "batch_text")
        self.assertEqual(state.payload["effects"], [previous])
        self.assertFalse(state.payload.get("batch_effects"))
        self.assertIn("Строка 2", self.message.answer.call_args.args[0])
        self.assertEqual(await self.services.requests.list_my_requests(telegram_id=101), [])
        await self.enter("Добавить Аэродинамический сюрикен 5")
        state = await self.services.conversations.get(telegram_id=101)
        self.assertEqual(len(state.payload["effects"]), 2)
        self.assertEqual(state.payload["effects"][0], previous)

    async def test_preview_survives_service_restart_and_old_confirmation_is_rejected(self):
        await self.open()
        await self.enter("Добавить Аэродинамический сюрикен 5")
        await self.enter("Награда")
        old = self.button("Отправить заявку").callback_data
        self.services = create_services(self.manager, documents=self.documents)
        await self.click("Отправить заявку")
        _, action, *parts = old.split(":")
        with self.assertRaises(ConflictError):
            await forms.handle_form_callback(self.message, self.services, 101, action, parts)
        (request,) = await self.services.requests.list_my_requests(telegram_id=101)
        self.assertEqual(len(request.payload["effects"]), 1)

    async def test_cancelling_a_batch_keeps_the_original_proposal(self):
        await self.open()
        await self.enter("Несуществующая команда")
        await self.click("Не добавлять")
        state = await self.services.conversations.get(telegram_id=101)
        self.assertEqual(state.step, "change_idle")
        self.assertEqual(state.payload["effects"], [])
        self.assertNotIn("batch_effects", state.payload)

    async def test_preview_has_one_unambiguous_cancel_input_button(self):
        await self.open()
        await self.enter("Добавить Аэродинамический сюрикен 5")
        buttons = [
            button for row in self.message.answer.call_args.kwargs["reply_markup"].inline_keyboard for button in row
        ]
        self.assertEqual(sum(button.text == "Отменить ввод" for button in buttons), 1)

    async def test_submission_requires_review_after_current_stat_changes(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.StatType).values(
                    stat_type_id=1, code="agility", name="Ловкость", kind="talent", sort_order=1
                )
            )
            connection.execute(
                sa.insert(db.CharacterStat).values(
                    character_id=11, stat_type_id=1, base_value=60, bonus_value=0, temporary_value=0
                )
            )
        await self.open()
        await self.enter("Ловкость +5")
        await self.enter("Результат тренировки")
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(db.CharacterStat).values(base_value=61))
        await self.click("Отправить заявку")
        self.assertIn("Проверьте обновлённую сводку", self.message.answer.call_args.args[0])
        self.assertEqual(await self.services.requests.list_my_requests(telegram_id=101), [])
        await self.click("Отправить заявку")
        (request,) = await self.services.requests.list_my_requests(telegram_id=101)
        self.assertEqual(request.status, "pending")

    async def test_packets_from_different_sections_share_one_reviewed_draft(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.StatType).values(
                    stat_type_id=1, code="agility", name="Ловкость", kind="talent", sort_order=1
                )
            )
            connection.execute(
                sa.insert(db.CharacterStat).values(
                    character_id=11, stat_type_id=1, base_value=60, bonus_value=0, temporary_value=0
                )
            )
        await self.open()
        await self.enter("Ловкость +5\nЛовкость -2 | временно")
        await self.click("Добавить ещё текстом")
        await self.enter("Добавить Аэродинамический сюрикен 5")
        state = await self.services.conversations.get(telegram_id=101)
        self.assertEqual([effect["kind"] for effect in state.payload["effects"]], ["stat", "stat", "inventory"])
        self.assertEqual(await self.services.requests.list_my_requests(telegram_id=101), [])
        with self.manager.engine.connect() as connection:
            self.assertEqual(connection.execute(sa.select(db.CharacterStat.base_value)).scalar_one(), Decimal(60))

    async def test_every_invalid_line_is_accessible_without_accepting_a_prefix(self):
        await self.open()
        await self.enter("\n".join(f"Неизвестная команда {number}" for number in range(1, 8)))
        first = self.message.answer.call_args.args[0]
        self.assertIn("Строка 1", first)
        self.assertIn("Строка 5", first)
        self.assertNotIn("Строка 6", first)
        await self.click("Замечания →")
        second = self.message.answer.call_args.args[0]
        self.assertIn("Строка 6", second)
        self.assertIn("Строка 7", second)
        await self.click("← Замечания")
        self.assertIn("Строка 1", self.message.answer.call_args.args[0])
        state = await self.services.conversations.get(telegram_id=101)
        self.assertEqual(state.payload["effects"], [])
