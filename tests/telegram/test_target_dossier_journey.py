"""The player can review and submit a target dossier from a message or a file."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.database import models as db
from sw_bot.integrations.documents.extract import extract_text
from sw_bot.interfaces.documents.dossier import DossierExportRenderer, render_document
from sw_bot.interfaces.telegram.handlers import forms
from sw_bot.shared.errors.common import AccessDeniedError
from tests.telegram import test_batch_change_journey as fixture


class TargetDossierJourneyTests(unittest.IsolatedAsyncioTestCase):
    setUp = fixture.BatchChangeJourneyTests.setUp
    button = fixture.BatchChangeJourneyTests.button
    click = fixture.BatchChangeJourneyTests.click
    enter = fixture.BatchChangeJourneyTests.enter
    open = fixture.BatchChangeJourneyTests.open

    async def printable_dossier(self):
        dossier = await self.services.character_queries.get_dossier(telegram_id=101, character_id=11)
        return DossierExportRenderer().render(dossier, "txt").decode("utf-8")

    async def preview_printable_dossier(self, text):
        return await self.services.dossier_changes.preview_target(telegram_id=101, character_id=11, text=text)

    async def test_village_admin_imports_another_characters_dossier_for_review(self):
        async def click(label):
            _, action, *parts = self.button(label).callback_data.split(":")
            await forms.handle_form_callback(self.message, self.services, 102, action, parts)

        async def enter(text):
            state = await self.services.conversations.get(telegram_id=102)
            self.message.text = text
            self.assertTrue(await forms.handle_form_message(self.message, self.services, 102, state))

        await forms.handle_form_callback(self.message, self.services, 102, "changes", ["11"])
        await click("Импортировать целевое досье")
        self.message.answer_document = AsyncMock()
        await click("Скачать шаблон из текущего досье")
        document = self.message.answer_document.await_args.args[0]
        self.assertIn("Досье персонажа #11", document.data.decode("utf-8"))

        with self.manager.engine.begin() as connection:
            component_id = connection.execute(
                sa.insert(db.ItemTemplate)
                .values(code="telegram-module", name="Шарнир")
                .returning(db.ItemTemplate.item_template_id)
            ).scalar_one()
            connection.execute(
                sa.insert(db.PuppetComponentProfile).values(
                    item_template_id=component_id, component_kind="mobility", slot_cost=2
                )
            )
        content = ("[Профиль]\nВозраст: 19\n[Кошелёк]\nБаланс: 27\nМарионетка «Сокол»:\n• Шарнир ×2").encode("utf-8")

        async def download(_document, *, destination):
            destination.write(content)

        self.message.document = SimpleNamespace(file_name="dossier.txt", file_size=len(content))
        self.message.bot = SimpleNamespace(download=download)
        try:
            await enter(None)
        finally:
            self.message.document = None
        self.assertIn("19", self.message.answer.call_args.args[0])
        self.assertIn("27", self.message.answer.call_args.args[0])
        self.assertIn("Марионетка «Сокол»", self.message.answer.call_args.args[0])
        self.assertIn("Слоты: 4", self.message.answer.call_args.args[0])

        await forms.handle_form_callback(self.message, self.services, 102, "changes", ["11"])
        await click("Импортировать целевое досье")
        self.assertIn("27", self.message.answer.call_args.args[0])
        await enter("Перенос проверенных данных")
        await click("Получатели уведомлений")
        await click("Назад")
        await click("Отправить заявку")
        (request,) = await self.services.requests.list_my_requests(telegram_id=102)
        self.assertEqual((request.status, request.subject_character_id), ("pending", 11))
        with self.manager.engine.connect() as connection:
            self.assertEqual(connection.scalar(sa.select(db.CharacterWallet.balance_ryo)), 0)
        await self.services.moderation.approve_request(telegram_id=103, request_id=request.request_id)
        with self.manager.engine.connect() as connection:
            self.assertEqual(connection.scalar(sa.select(db.Character.age)), 19)
            self.assertEqual(connection.scalar(sa.select(db.WalletTransaction.balance_after_ryo)), 27)
            self.assertEqual(connection.scalar(sa.select(db.DossierPuppet.name)), "Сокол")

    async def test_staff_target_confirmation_and_resume_recheck_current_village(self):
        await forms.handle_form_callback(self.message, self.services, 102, "targetresume", ["11"])
        for text in ("Возраст: 19", "Перенос проверенных данных"):
            state = await self.services.conversations.get(telegram_id=102)
            self.message.text = text
            self.assertTrue(await forms.handle_form_message(self.message, self.services, 102, state))
        _, action, *parts = self.button("Отправить заявку").callback_data.split(":")
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(db.Character).where(db.Character.character_id == 11).values(village_id=8))
        with self.assertRaises(AccessDeniedError):
            await forms.handle_form_callback(self.message, self.services, 102, action, parts)
        with self.assertRaises(AccessDeniedError):
            await forms.handle_form_callback(self.message, self.services, 102, "targetresume", ["11"])
        self.assertEqual(await self.services.requests.list_my_requests(telegram_id=102), [])

    async def test_village_admin_can_start_target_after_resuming_a_batch_with_errors(self):
        await forms.handle_form_callback(self.message, self.services, 102, "changes", ["11"])
        state = await self.services.conversations.get(telegram_id=102)
        self.message.text = "Команда с ошибкой"
        self.assertTrue(await forms.handle_form_message(self.message, self.services, 102, state))
        draft = await self.services.conversations.get(telegram_id=102)
        self.assertTrue(draft.payload["batch_issues"])
        await forms.handle_form_callback(self.message, self.services, 102, "changes", ["11"])
        _, action, *parts = self.button("Импортировать целевое досье").callback_data.split(":")
        await forms.handle_form_callback(self.message, self.services, 102, action, parts)
        state = await self.services.conversations.get(telegram_id=102)
        self.assertEqual(state.step, "target_input")

    async def test_target_file_uses_the_same_preview_and_one_reviewed_submission(self):
        await self.open()
        await self.click("Импортировать целевое досье")
        source = "[Профиль]\nВозраст: 19\n[Кошелёк]\nБаланс: 27".encode("utf-8")

        async def download(_document, *, destination):
            destination.write(source)

        self.message.document = SimpleNamespace(file_name="dossier.txt", file_size=len(source))
        self.message.bot = SimpleNamespace(download=download)
        try:
            await self.enter(None)
        finally:
            self.message.document = None
        self.assertIn("27", self.message.answer.call_args.args[0])
        self.assertIn("19", self.message.answer.call_args.args[0])
        self.assertEqual(await self.services.requests.list_my_requests(telegram_id=101), [])
        await self.enter("Согласовано по итогам игры")
        await self.click("Отправить заявку")
        (request,) = await self.services.requests.list_my_requests(telegram_id=101)
        self.assertEqual(request.status, "pending")
        with self.manager.engine.connect() as connection:
            self.assertEqual(connection.execute(sa.select(db.CharacterWallet.balance_ryo)).scalar_one(), 0)
        await self.services.moderation.approve_request(telegram_id=103, request_id=request.request_id)
        with self.manager.engine.connect() as connection:
            self.assertEqual(connection.scalar(sa.select(db.WalletTransaction.balance_after_ryo)), 27)
            self.assertEqual(
                connection.execute(sa.select(db.Character.age).where(db.Character.character_id == 11)).scalar_one(), 19
            )

    async def test_target_text_does_not_touch_an_omitted_inventory(self):
        await self.open()
        await self.click("Импортировать целевое досье")
        await self.enter("[Кошелёк]\nБаланс: 25")
        await self.enter("Награда по итогам игры")
        await self.click("Отправить заявку")
        (request,) = await self.services.requests.list_my_requests(telegram_id=101)
        await self.services.moderation.approve_request(telegram_id=103, request_id=request.request_id)
        with self.manager.engine.connect() as connection:
            self.assertEqual(connection.execute(sa.select(db.InventoryItem.quantity)).scalar_one(), 10)

    async def test_pasted_formatting_marks_preserve_target_preview(self):
        await self.open()
        await self.click("Импортировать целевое досье")
        await self.enter("\ufeff\u200e[Профиль]\n\u200eВозраст: 19\n\u200f[Кошелёк]\n\ufeffБаланс: 27")
        self.assertIn("19", self.message.answer.call_args.args[0])
        self.assertIn("27", self.message.answer.call_args.args[0])

    async def test_docx_and_pdf_with_a_text_layer_preserve_the_target_fields(self):
        for format in ("docx", "pdf"):
            with self.subTest(format=format):
                content = render_document("[Профиль]", ["Возраст: 19"], format)
                text = extract_text(content, f"target.{format}", strip_page_numbers=True)
                preview = await self.services.dossier_changes.preview_target(
                    telegram_id=101, character_id=11, text=text
                )
                self.assertEqual([(row["effect"]["field"], row["after"]) for row in preview["changes"]], [("age", 19)])

    async def test_target_and_manual_drafts_can_be_resumed_independently(self):
        await self.open()
        await self.enter("Добавить Аэродинамический сюрикен 5")
        await self.click("Импортировать целевое досье")
        await self.enter("Возраст: 19")
        old_button = self.button("Заменить целевое досье").callback_data
        await self.open()
        self.assertIn("Аэродинамический сюрикен", self.message.answer.call_args.args[0])
        _, action, *parts = old_button.split(":")
        with self.assertRaises(ConflictError):
            await forms.handle_form_callback(self.message, self.services, 101, action, parts)
        await self.click("Импортировать целевое досье")
        self.assertIn("Возраст", self.message.answer.call_args.args[0])
        self.assertIn("19", self.message.answer.call_args.args[0])
        self.assertEqual(await self.services.requests.list_my_requests(telegram_id=101), [])

    async def test_normal_dossier_export_can_be_used_as_the_target(self):
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(db.Character).where(db.Character.character_id == 11).values(age=17))
            connection.execute(
                sa.insert(db.InventoryItem).values(
                    inventory_item_id=82, character_id=11, item_template_id=71, quantity=3, location="carried"
                )
            )
        dossier = await self.services.character_queries.get_dossier(telegram_id=101, character_id=11)
        source = DossierExportRenderer().render(dossier, "txt").decode("utf-8")
        current = await self.services.dossier_changes.preview_target(telegram_id=101, character_id=11, text=source)
        self.assertEqual(current["changes"], [])
        desired = source.replace("Возраст: 17", "Возраст: 19")
        changed = await self.services.dossier_changes.preview_target(telegram_id=101, character_id=11, text=desired)
        self.assertEqual([(row["effect"]["field"], row["after"]) for row in changed["changes"]], [("age", 19)])
        desired = source.replace("Кунай ×10", "Кунай ×8")
        preview = await self.services.dossier_changes.preview_target(telegram_id=101, character_id=11, text=desired)
        self.assertEqual(
            [(row["effect"]["inventory_item_id"], row["after"]["quantity"]) for row in preview["changes"]],
            [(81, 8)],
        )

    async def test_printable_origin_link_can_be_updated_without_dropping_hidden_legacy_links(self):
        old_url = "https://example.org/origin"
        new_url = "https://example.org/new-origin"
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.Character).where(db.Character.character_id == 11).values(origin_post_urls=[old_url])
            )
        source = await self.printable_dossier()
        desired = source.replace(old_url, new_url)
        preview = await self.preview_printable_dossier(desired)
        self.assertEqual(
            [(row["effect"]["field"], row["after"]) for row in preview["changes"]],
            [("origin_post_urls", [new_url])],
        )
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.Character)
                .where(db.Character.character_id == 11)
                .values(origin_post_urls=[old_url, "https://example.org/historical-origin"])
            )
        self.assertEqual((await self.preview_printable_dossier(source))["changes"], [])
        with self.assertRaises(ApplicationValidationError):
            await self.preview_printable_dossier(desired)

    async def test_printable_stats_only_change_recorded_components(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.StatType).values(
                    stat_type_id=1, code="agility", name="Ловкость", kind="talent", sort_order=1
                )
            )
            connection.execute(
                sa.insert(db.CharacterStat).values(
                    character_id=11, stat_type_id=1, base_value=60, bonus_value=3, temporary_value=2
                )
            )
            connection.execute(
                sa.update(db.ItemTemplate)
                .where(db.ItemTemplate.item_template_id == 71)
                .values(equipped_stat_modifiers={"agility": 5})
            )
            connection.execute(
                sa.insert(db.InventoryItem).values(
                    inventory_item_id=82, character_id=11, item_template_id=71, quantity=1, location="equipped"
                )
            )
        source = await self.printable_dossier()
        stat = "Ловкость: 60 (+3; временно +7) = 70"
        self.assertIn(stat, source)
        desired = source.replace(stat, "Ловкость: 63 (−2; временно +8) = 69")
        preview = await self.preview_printable_dossier(desired)
        self.assertEqual(
            {row["effect"]["component"]: row["after"] for row in preview["changes"]},
            {"base": 63, "bonus": -2, "temporary": 3},
        )
        with self.assertRaises(ApplicationValidationError):
            await self.preview_printable_dossier(source.replace("= 70", "= 100"))
        with self.assertRaises(ApplicationValidationError):
            await self.preview_printable_dossier(source.replace("(+5)", "(+50)"))
        template = await self.services.dossier_changes.get_target_text(telegram_id=101, character_id=11)
        self.assertIn("Временный бонус: 2", template)
        self.assertEqual((await self.preview_printable_dossier(template))["changes"], [])

    async def test_printable_feature_changes_keep_description_paragraphs_and_existing_types(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.CharacterFeature).values(
                    feature_id=16,
                    character_id=11,
                    feature_type="seal",
                    name="Личная печать",
                    description="Первый абзац.\n\nВторой абзац.",
                )
            )
        source = await self.printable_dossier()
        desired = source.replace("Второй абзац.", "Другой текст.").replace(
            "Другие особенности:", "Травмы:\n\n• Шрам\nПосле боя.\n\nДругие особенности:"
        )
        preview = await self.preview_printable_dossier(desired)
        edits = {row["effect"]["action"]: row["after"] for row in preview["changes"]}
        self.assertEqual(edits["update"]["description"], "Первый абзац.\n\nДругой текст.")
        self.assertEqual(edits["update"]["feature_type"], "seal")
        self.assertEqual((edits["add"]["name"], edits["add"]["feature_type"]), ("Шрам", "injury"))
        with self.assertRaises(ApplicationValidationError):
            await self.preview_printable_dossier(source.replace("• Личная печать", "• Другая печать"))

    async def test_printable_technique_keeps_catalog_details_and_sealed_status(self):
        with self.manager.engine.begin() as connection:
            for identifier, name, reviewed in ((1, "Нити чакры", True), (2, "Тайный приём", False)):
                connection.execute(
                    sa.insert(db.CombatTechnique).values(
                        combat_technique_id=identifier, name=name, rank="E", access_reviewed=reviewed
                    )
                )
                connection.execute(
                    sa.insert(db.CharacterCombatTechnique).values(
                        character_id=11, combat_technique_id=identifier, status="sealed", training_posts=2
                    )
                )
            connection.execute(
                sa.insert(db.CombatTechnique).values(
                    combat_technique_id=3, name="Воздушный шаг", rank="E", access_reviewed=True
                )
            )
        source = await self.printable_dossier()
        self.assertNotIn("Тайный приём", source)
        social_heading = next(line for line in source.splitlines() if line.endswith(" Социальные техники"))
        end_of_combat = "\n\n" + social_heading
        preview = await self.preview_printable_dossier(
            source.replace(end_of_combat, "\n\n• Воздушный шаг [E]" + end_of_combat)
        )
        self.assertEqual(
            [(effect["action"], effect["combat_technique_id"]) for effect in preview["effects"]],
            [("grant", 3)],
        )
        before, _, remaining = source.partition("• Нити чакры [E]")
        with self.assertRaises(ApplicationValidationError):
            await self.preview_printable_dossier(
                before + "• Нити чакры [E]" + end_of_combat + remaining.split(end_of_combat, 1)[1]
            )
