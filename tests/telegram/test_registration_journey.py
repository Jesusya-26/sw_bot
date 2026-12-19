"""Registration evidence is reviewed before a player can upload a dossier."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.bootstrap.services import create_services
from sw_bot.database import models as db
from sw_bot.interfaces.telegram.handlers import form_review, forms
from sw_bot.interfaces.telegram.handlers.imports import handle_import_callback
from tests.business import test_workflow as fixture
from tests.business.documents import MemoryDocumentStore


class RegistrationJourneyTests(unittest.IsolatedAsyncioTestCase):
    manager: object

    def setUp(self):
        fixture.WorkflowTests.setUp(self)
        self.documents = MemoryDocumentStore()
        self.services = create_services(self.manager, documents=self.documents)
        self.message = SimpleNamespace(answer=AsyncMock(), text=None, document=None)
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.TelegramUser).where(db.TelegramUser.user_id == 3).values(is_superadmin=True)
            )
            connection.execute(
                sa.update(db.TelegramUser).where(db.TelegramUser.user_id == 2).values(is_questionnaire_reviewer=True)
            )
            connection.execute(sa.insert(db.TelegramUser).values(user_id=4, telegram_id=104, username="new_player"))

    def buttons(self):
        return [
            button for row in self.message.answer.call_args.kwargs["reply_markup"].inline_keyboard for button in row
        ]

    async def click(self, label):
        button = next((button for button in self.buttons() if button.text == label), None)
        self.assertIsNotNone(button, f"Нет кнопки {label}")
        _, action, *parts = button.callback_data.split(":")
        self.assertTrue(await forms.handle_form_callback(self.message, self.services, 104, action, parts))

    async def enter(self, text):
        state = await self.services.conversations.get(telegram_id=104)
        self.message.text = text
        self.assertTrue(await forms.handle_form_message(self.message, self.services, 104, state))

    async def open(self):
        self.assertTrue(await forms.handle_form_callback(self.message, self.services, 104, "register", []))

    async def open_origin(self):
        await self.open()
        await self.click("Указать ссылку на анкету")
        await self.enter("https://t.me/c/12345/100")
        await self.click("Коноха")

    async def choose_origin(self, label):
        await self.open_origin()
        await self.click(label)
        if label == "Бесклановый без бонуса":
            await self.enter("https://t.me/c/12345/200")

    async def test_entry_offers_registration_instead_of_an_upload(self):
        await self.open()
        self.assertIn("Указать ссылку на анкету", [button.text for button in self.buttons()])
        self.assertFalse(any(button.callback_data == "sw:istart" for button in self.buttons()))

    async def test_archive_is_accessible_before_a_new_registration(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.Character).values(
                    character_id=21, user_id=4, name="Старый герой", village_id=7, status="dead", is_active=False
                )
            )
        await self.open()
        await self.click("Архив персонажей")
        self.assertTrue(any("Старый герой" in button.text for button in self.buttons()))
        self.assertEqual(await self.services.requests.list_my_requests(telegram_id=104), [])

    async def test_foreign_origin_warns_both_sides_and_allows_approval(self):
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(db.Clan).values(clan_id=91, village_id=8, name="Узумаки"))
        await self.choose_origin("Узумаки")
        warning = "Выбор должен подтвердить администратор"
        self.assertIn(warning, self.message.answer.call_args.args[0])
        await self.enter("https://t.me/c/12345/200")
        self.assertIn(warning, self.message.answer.call_args.args[0])
        await self.click("Отправить на проверку")
        request = (await self.services.requests.list_my_requests(telegram_id=104))[0]
        await form_review.review_card(self.message, self.services, 102, request.request_id)
        self.assertIn(warning, self.message.answer.call_args.args[0])
        await self.services.moderation.approve_request(telegram_id=102, request_id=request.request_id)
        await handle_import_callback(self.message, self.services, 104, "istart", [])
        self.assertEqual("import_collect", (await self.services.conversations.get(telegram_id=104)).step)

    async def test_registration_selects_a_role_without_a_clanless_bonus(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.Clan).values(clan_id=90, name="Шестирукий паук", affiliation_kind="role", role_capacity=1)
            )
            connection.execute(sa.insert(db.Clan).values(clan_id=91, village_id=7, name="Местный клан"))
        await self.open_origin()
        self.assertIn("Происхождение", self.message.answer.call_args.args[0])
        labels = {button.text for button in self.buttons()}
        self.assertTrue({"Местный клан", "Шестирукий паук", "Бесклановый без бонуса"} <= labels)
        await self.click("Шестирукий паук")
        await self.enter("https://t.me/c/12345/200")
        self.assertIn("Роль: Шестирукий паук", self.message.answer.call_args.args[0])
        await self.click("Отправить на проверку")
        request = (await self.services.requests.list_my_requests(telegram_id=104))[0]
        self.assertEqual(90, request.payload["clan_id"])
        self.assertIsNone(request.payload["clanless_bonus_kind"])

    async def test_clanless_without_bonus_submits_one_origin_post(self):
        await self.choose_origin("Бесклановый без бонуса")
        await self.click("Отправить на проверку")
        requests = await self.services.requests.list_my_requests(telegram_id=104)
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0].request_type, "character_registration")
        self.assertEqual(requests[0].payload["questionnaire_url"], "https://t.me/c/12345/100")
        self.assertEqual(requests[0].payload["origin_post_urls"], ["https://t.me/c/12345/200"])
        self.assertEqual(requests[0].status, "pending")
        self.assertIsNone(await self.services.conversations.get(telegram_id=104))

    async def test_bonus_requires_a_post_and_approval_then_unlocks_upload(self):
        await self.choose_origin("Бесклановый с бонусом")
        await self.click("Дополнительные характеристики")
        with self.assertRaises(ApplicationValidationError):
            await self.enter("нет")
        await self.enter("https://t.me/c/12345/200")
        await self.click("Отправить на проверку")
        request = (await self.services.requests.list_my_requests(telegram_id=104))[0]
        await handle_import_callback(self.message, self.services, 104, "istart", [])
        state = await self.services.conversations.get(telegram_id=104)
        self.assertTrue(state is None or not state.step.startswith("import_"))
        await self.services.moderation.approve_request(telegram_id=102, request_id=request.request_id)
        await handle_import_callback(self.message, self.services, 104, "istart", [])
        state = await self.services.conversations.get(telegram_id=104)
        self.assertEqual(state.step, "import_collect")
        draft = await self.services.dossiers.get_draft(telegram_id=104)
        self.assertEqual(draft.payload["registration_request_id"], request.request_id)

    async def test_confirmation_survives_restart_and_an_old_button_cannot_submit_twice(self):
        await self.choose_origin("Бесклановый без бонуса")
        old = next(button.callback_data for button in self.buttons() if button.text == "Отправить на проверку")
        self.services = create_services(self.manager, documents=self.documents)
        await self.click("Отправить на проверку")
        _, action, *parts = old.split(":")
        with self.assertRaises(ConflictError):
            await forms.handle_form_callback(self.message, self.services, 104, action, parts)
        self.assertEqual(len(await self.services.requests.list_my_requests(telegram_id=104)), 1)

    async def test_clan_correction_is_confirmed_from_the_pending_dossier_card(self):
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(db.Clan).values(clan_id=88, village_id=7, name="Ушинатта"))
        await self.choose_origin("Бесклановый без бонуса")
        await self.click("Отправить на проверку")
        origin = (await self.services.requests.list_my_requests(telegram_id=104))[0]
        await self.services.moderation.approve_request(telegram_id=102, request_id=origin.request_id)
        dossier = self.services.dossiers
        draft = await dossier.start_import(telegram_id=104)
        draft = await dossier.add_source(
            telegram_id=104, draft_id=draft.draft_id, text="Имя: Новый герой\nРанг: Генин\nКлан: Ушинатта"
        )
        draft = await dossier.parse_source(telegram_id=104, draft_id=draft.draft_id)
        request = await dossier.submit_import(telegram_id=104, draft_id=draft.draft_id)
        await form_review.review_card(self.message, self.services, 103, request.request_id)
        button = next(button for button in self.buttons() if button.text == "Подтвердить исправление клана")
        _, action, *parts = button.callback_data.split(":")
        self.assertTrue(await forms.handle_form_callback(self.message, self.services, 103, action, parts))
        review = await self.services.moderation.get_review_card(telegram_id=103, request_id=request.request_id)
        self.assertTrue(review.can_approve, review.issues)
        self.assertTrue(any(button.callback_data.startswith("sw:approve:") for button in self.buttons()))
        with self.assertRaises(ConflictError):
            await forms.handle_form_callback(self.message, self.services, 103, action, parts)

    async def test_pending_registration_cannot_be_opened_as_a_second_submission(self):
        await self.choose_origin("Бесклановый без бонуса")
        await self.click("Отправить на проверку")
        await self.open()
        self.assertIn("на рассмотрении", self.message.answer.call_args.args[0].lower())
        self.assertFalse(any(button.text == "Указать ссылку на анкету" for button in self.buttons()))

    async def test_admin_reviews_links_with_names_and_approval_does_not_create_a_character(self):
        await self.choose_origin("Бесклановый без бонуса")
        await self.click("Отправить на проверку")
        request = (await self.services.requests.list_my_requests(telegram_id=104))[0]
        await form_review.review_card(self.message, self.services, 102, request.request_id)
        text = self.message.answer.call_args.args[0]
        self.assertIn("https://t.me/c/12345/100", text)
        self.assertIn("Коноха", text)
        self.assertNotIn("questionnaire_url", text)
        self.assertNotIn("clanless_bonus_kind", text)
        button = next(button for button in self.buttons() if button.text == "Одобрить показанный результат")
        _, action, *parts = button.callback_data.split(":")
        await forms.handle_form_callback(self.message, self.services, 102, action, parts)
        self.assertEqual((await self.services.registration.get_state(telegram_id=104)).state, "approved")
        with self.manager.engine.connect() as connection:
            self.assertEqual(connection.execute(sa.select(db.Character.character_id)).all(), [(11,)])

    async def test_questionnaire_confirmation_explains_automatic_routing(self):
        await self.choose_origin("Бесклановый без бонуса")
        labels = [button.text for button in self.buttons()]
        self.assertNotIn("Получатели уведомлений", labels)
        self.assertIn("Отправить на проверку", labels)
        self.assertIn("анкетологам", self.message.answer.call_args.args[0])

    async def test_questionnaire_reviewer_menu_only_links_to_questionnaires(self):
        from sw_bot.interfaces.telegram.handlers.navigation import show_admin

        with self.manager.engine.begin() as connection:
            connection.execute(sa.delete(db.VillageAdmin).where(db.VillageAdmin.user_id == 2))
        await show_admin(self.message, self.services, 102)
        self.assertEqual([button.text for button in self.buttons()], ["Проверка анкет"])
