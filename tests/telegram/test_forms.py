"""Persistent form behavior against real application services and local SQL."""

import shutil
import unittest
from pathlib import Path
from uuid import uuid4

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.bootstrap.services import create_services
from sw_bot.database import models as db
from sw_bot.interfaces.telegram.handlers import form_effects, forms, navigation
from tests.business.documents import MemoryDocumentStore
from tests.business.registration import seed_approved_registration
from tests.business.storage import SqlManager
from tests.telegram.test_import_flow import Message


class FormFlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.directory = Path("dist/form-flow-tests").resolve() / uuid4().hex
        self.services = create_services(self.manager, documents=MemoryDocumentStore())
        self.addCleanup(self.cleanup_directory)
        self.message = Message()
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.TelegramUser), [{"user_id": 1, "telegram_id": 101}, {"user_id": 2, "telegram_id": 102}]
            )
            connection.execute(sa.insert(db.Village).values(village_id=1, code="konoha", name="Коноха"))
            connection.execute(sa.insert(db.VillageAdmin).values(user_id=2, village_id=1))
            connection.execute(
                sa.insert(db.Rank),
                [
                    {"rank_id": 1, "code": "genin", "name": "Генин", "sort_order": 1},
                    {"rank_id": 2, "code": "chunin", "name": "Чунин", "sort_order": 2},
                ],
            )
            connection.execute(
                sa.insert(db.Character).values(
                    character_id=1, user_id=1, name="Куби", village_id=1, rank_id=1, status="active", is_active=True
                )
            )
            connection.execute(
                sa.insert(db.StatType).values(stat_type_id=1, code="chakra", name="Чакра", kind="talent", sort_order=1)
            )
            connection.execute(
                sa.insert(db.CharacterStat).values(
                    character_id=1, stat_type_id=1, base_value=10, bonus_value=0, temporary_value=0
                )
            )
            connection.execute(sa.insert(db.ShinobiClass).values(class_id=1, code="fighter", name="Боец"))
            connection.execute(
                sa.insert(db.CharacterClass),
                [
                    {"character_class_id": 1, "character_id": 1, "class_id": 1},
                    {"character_class_id": 2, "character_id": 1, "class_id": 1},
                ],
            )

    def cleanup_directory(self):
        if self.directory.exists():
            if not self.directory.is_relative_to(Path("dist/form-flow-tests").resolve()):
                raise AssertionError("Unsafe cleanup directory")
            shutil.rmtree(self.directory)

    def button(self, title):
        for _, kwargs in reversed(self.message.answers):
            for row in getattr(kwargs.get("reply_markup"), "inline_keyboard", []):
                for button in row:
                    if button.text == title:
                        return button.callback_data
        raise AssertionError(f"Missing button {title!r}")

    async def test_stat_picker_uses_recorded_categories_and_allows_manual_catalog_names(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.StatType),
                [
                    {"stat_type_id": 2, "code": "endurance", "name": "Стойкость", "kind": "skill", "sort_order": 2},
                    {
                        "stat_type_id": 3,
                        "code": "wind_control",
                        "name": "Ветер",
                        "kind": "chakra_control",
                        "sort_order": 3,
                    },
                ],
            )
            connection.execute(
                sa.insert(db.CharacterStat).values(
                    character_id=1,
                    stat_type_id=2,
                    base_value=60,
                    bonus_value=0,
                    temporary_value=0,
                )
            )
        await form_effects.effect_question(
            self.message,
            self.services,
            101,
            {"effect": {"kind": "stat", "character_id": 1}, "character_id": 1},
        )
        state = await self.services.conversations.get(telegram_id=101)
        self.assertEqual([1, {"stat_page": 1}, {"stat_name": True}], state.payload["choices"])
        await forms.form_choice(self.message, self.services, 101, state, {"stat_page": 1})
        state = await self.services.conversations.get(telegram_id=101)
        self.assertEqual([2, {"stat_page": 0}, {"stat_name": True}], state.payload["choices"])
        await forms.form_choice(self.message, self.services, 101, state, {"stat_name": True})
        state = await self.services.conversations.get(telegram_id=101)
        self.message.text = "Ветер"
        await forms.handle_form_message(self.message, self.services, 101, state)
        state = await self.services.conversations.get(telegram_id=101)
        self.assertEqual(3, state.payload["effect"]["stat_type_id"])

    async def callback(self, data, *, telegram_id=102):
        prefix, action, *parts = data.split(":")
        self.assertEqual(prefix, "sw")
        self.assertTrue(await forms.handle_form_callback(self.message, self.services, telegram_id, action, parts))

    async def choose(self, title, *, telegram_id=102):
        await self.callback(self.button(title), telegram_id=telegram_id)

    async def text(self, text, *, telegram_id=102):
        self.message.text = text
        state = await self.services.conversations.get(telegram_id=telegram_id)
        self.assertTrue(await forms.handle_form_message(self.message, self.services, telegram_id, state))

    async def test_stale_choice_cannot_apply_to_a_reopened_profile_form(self):
        await self.callback("sw:profile:1", telegram_id=101)
        old = self.button("Возраст")
        await self.callback("sw:profile:1", telegram_id=101)
        with self.assertRaises(ConflictError):
            await self.callback(old, telegram_id=101)
        self.assertEqual((await self.services.conversations.get(telegram_id=101)).step, "profile_field")

    async def test_catalog_search_retains_rank_choice_and_human_name(self):
        await self.callback("sw:status:1")
        await self.choose("Ранг")
        await self.choose("Поиск по названию")
        await self.text("Чунин")
        await self.choose("Чунин")
        state = await self.services.conversations.get(telegram_id=102)
        self.assertEqual(state.payload["changes"], {"rank_id": 2})
        self.assertIn("Чунин", self.message.answers[-1][0])

    async def test_profile_preview_separates_current_and_literal_proposed_name(self):
        await self.callback("sw:profile:1", telegram_id=101)
        await self.choose("Имя", telegram_id=101)
        self.assertIn("Куби", self.message.answers[-1][0])
        proposed = "<b>Куби & Лис</b> _новый_"
        await self.text(proposed, telegram_id=101)
        await self.choose("Предпросмотр и отправка", telegram_id=101)
        preview = self.message.answers[-1][0]
        before, after = preview.split("\n\nПосле:\n", 1)
        self.assertIn("\n\nДо:\n", before)
        self.assertIn("Имя: Куби", before)
        self.assertIn(proposed, after)
        with self.manager.engine.connect() as connection:
            self.assertEqual(connection.execute(sa.select(db.Character.name)).scalar_one(), "Куби")
        state = await self.services.conversations.get(telegram_id=101)
        self.assertEqual(state.payload["changes"], {"name": proposed})
        self.assertEqual(state.payload["choices"], [True, {"notification_recipients": True}])

    async def test_empty_catalog_explains_search_without_changing_raw_choices(self):
        await self.callback("sw:status:1")
        await self.choose("Клан")
        text, kwargs = self.message.answers[-1]
        self.assertIn("не найдены", text.lower())
        self.assertIn("поиск", text.lower())
        state = await self.services.conversations.get(telegram_id=102)
        self.assertEqual(state.payload["choices"], [{"search": "clan", "next": "profile_catalog"}, None])
        self.assertTrue(all(len(button.text) <= 80 for row in kwargs["reply_markup"].inline_keyboard for button in row))
        await self.choose("Поиск по названию")
        self.assertEqual((await self.services.conversations.get(telegram_id=102)).step, "lookup_search")

    async def test_user_access_confirmation_names_target_and_defers_change(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.TelegramUser).where(db.TelegramUser.user_id == 2).values(is_superadmin=True)
            )
            connection.execute(
                sa.update(db.TelegramUser).where(db.TelegramUser.user_id == 1).values(first_name="<Куби & Лис>")
            )
        await self.callback("sw:user:1")
        await self.choose("Заблокировать")
        preview = self.message.answers[-1][0]
        self.assertIn("<Куби & Лис>", preview)
        self.assertIn("Заблокировать", preview)
        with self.manager.engine.connect() as connection:
            self.assertFalse(
                connection.execute(
                    sa.select(db.TelegramUser.is_blocked).where(db.TelegramUser.user_id == 1)
                ).scalar_one()
            )
        await self.choose("Подтвердить")
        with self.manager.engine.connect() as connection:
            self.assertTrue(
                connection.execute(
                    sa.select(db.TelegramUser.is_blocked).where(db.TelegramUser.user_id == 1)
                ).scalar_one()
            )

    async def test_review_collection_edits_do_not_change_submitted_snapshot(self):
        # A separate owner without a playable character may submit a first dossier.
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(db.TelegramUser).values(user_id=3, telegram_id=103))
            seed_approved_registration(connection, owner_user_id=3, village_id=1, reviewer_user_id=2)
        draft = await self.services.dossiers.start_import(telegram_id=103)
        draft = await self.services.dossiers.add_source(
            telegram_id=103, draft_id=draft.draft_id, text="Имя: Новичок\nДеревня: Коноха\nРанг: Генин"
        )
        await self.services.dossiers.parse_source(telegram_id=103, draft_id=draft.draft_id)
        request = await self.services.dossiers.submit_import(telegram_id=103, draft_id=draft.draft_id)
        await self.callback(f"sw:rlist:{request.request_id}")
        await self.choose("Особенность")
        await self.choose("Добавить запись")
        await self.text("Новый талант")
        card = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        self.assertEqual(card.snapshot["features"][0]["name"], "Новый талант")
        await self.callback(f"sw:rlist:{request.request_id}")
        await self.choose("Особенность")
        await self.choose("Удалить: Новый талант")
        card = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        self.assertEqual(card.snapshot["features"], [])
        with self.manager.engine.connect() as connection:
            original = connection.execute(
                sa.select(db.DossierImport.snapshot).where(db.DossierImport.request_id == request.request_id)
            ).scalar_one()
        self.assertEqual(original["features"], [])

    async def test_stat_editor_and_preview_name_exact_target_without_applying_changes(self):
        await self.callback("sw:adjust:1")
        await self.choose("Характеристика")
        await self.choose("Чакра")
        await self.choose("Бонус")
        await self.text("+2")
        self.assertIn("Чакра", self.message.answers[-1][0])
        self.assertIn("Бонус", self.message.answers[-1][0])
        await self.choose("Предпросмотр и отправка")
        self.assertIn("Чакра", self.message.answers[-1][0])
        self.assertIn("Бонус", self.message.answers[-1][0])
        self.assertIn("\n\nДо:\n", self.message.answers[-1][0])
        self.assertIn("\n\nПосле:\n", self.message.answers[-1][0])
        with self.manager.engine.connect() as connection:
            bonus = connection.execute(sa.select(db.CharacterStat.bonus_value)).scalar_one()
        self.assertEqual(bonus, 0)

    async def test_class_removal_preview_distinguishes_repeated_acquisition(self):
        await self.callback("sw:adjust:1")
        await self.choose("Класс")
        await self.choose("Снять")
        await self.choose("Боец · получение 2")
        self.assertIn("Боец", self.message.answers[-1][0])
        self.assertIn("получение 2", self.message.answers[-1][0])
        state = await self.services.conversations.get(telegram_id=102)
        self.assertEqual(state.payload["effects"][0]["character_class_id"], 2)

    async def test_invalid_review_number_is_an_expected_validation_failure(self):
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(db.TelegramUser).values(user_id=3, telegram_id=103))
            seed_approved_registration(connection, owner_user_id=3, village_id=1, reviewer_user_id=2)
        draft = await self.services.dossiers.start_import(telegram_id=103)
        await self.services.dossiers.add_source(
            telegram_id=103, draft_id=draft.draft_id, text="Имя: Новичок\nДеревня: Коноха\nРанг: Генин"
        )
        await self.services.dossiers.parse_source(telegram_id=103, draft_id=draft.draft_id)
        request = await self.services.dossiers.submit_import(telegram_id=103, draft_id=draft.draft_id)
        await self.callback(f"sw:redit:{request.request_id}:0")
        await self.choose("Основная информация")
        await self.choose("Профиль")
        await self.choose("Рост, см")
        with self.assertRaises(ApplicationValidationError) as caught:
            await self.text("не число")
        self.assertTrue(caught.exception.public_message)
        self.assertIsNone(
            (await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)).snapshot[
                "profile"
            ]["height_cm"]
        )

    async def test_request_buttons_use_russian_types_and_bound_descriptions(self):
        post = await self.services.posts.submit_post(
            telegram_id=101,
            character_id=1,
            url="https://example.org/post",
            post_type="solo",
            submission_key="post-label",
        )
        await navigation.requests_list(self.message, self.services, 101)
        labels = [button.text for row in self.message.answers[-1][1]["reply_markup"].inline_keyboard for button in row]
        self.assertIn(f"№{post.request_id} · На рассмотрении · Игровой пост", labels)
        await self.services.workflow.submit_adjustment(
            telegram_id=102,
            character_id=1,
            effects=[{"kind": "stat", "character_id": 1, "stat_type_id": 1, "component": "bonus", "delta": "1"}],
            description="д" * 200,
            submission_key="long-label",
        )
        await navigation.requests_list(self.message, self.services, 102)
        self.assertTrue(
            all(
                len(button.text) <= 80
                for row in self.message.answers[-1][1]["reply_markup"].inline_keyboard
                for button in row
            )
        )

    async def test_review_can_add_personal_profile_and_select_feature_by_name(self):
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(db.TelegramUser).values(user_id=3, telegram_id=103))
            seed_approved_registration(connection, owner_user_id=3, village_id=1, reviewer_user_id=2)
        draft = await self.services.dossiers.start_import(telegram_id=103)
        await self.services.dossiers.add_source(
            telegram_id=103, draft_id=draft.draft_id, text="Имя: Новичок\nДеревня: Коноха\nРанг: Генин"
        )
        draft = await self.services.dossiers.parse_source(telegram_id=103, draft_id=draft.draft_id)
        snapshot = draft.payload["snapshot"]
        snapshot["features"] = [{"name": "Особый талант", "feature_type": "unique_talent", "description": "Правило"}]
        snapshot["inventory"] = [{"key": "kunai", "name": "Кунай", "quantity": "1", "location": "carried"}]
        draft = await self.services.dossiers.update_draft(
            telegram_id=103, draft_id=draft.draft_id, snapshot=snapshot, expected_revision=draft.version
        )
        request = await self.services.dossiers.submit_import(telegram_id=103, draft_id=draft.draft_id)
        await self.callback(f"sw:rext:{request.request_id}")
        await self.choose("Кунай")
        await self.choose("Добавить: Личное запечатывание")
        card = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        self.assertEqual(card.snapshot["schema_version"], 2)
        await self.callback(f"sw:redit:{request.request_id}:0")
        await self.choose("Кошелёк и инвентарь")
        await self.choose("Кунай")
        await self.choose("⚠ Талант, разрешающий запечатывание")
        await self.choose("Особый талант")
        card = await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)
        self.assertEqual(
            card.snapshot["inventory"][0]["sealing_profile"]["source_feature_key"], card.snapshot["features"][0]["key"]
        )
        with self.manager.engine.connect() as connection:
            original = connection.execute(
                sa.select(db.DossierImport.snapshot).where(db.DossierImport.request_id == request.request_id)
            ).scalar_one()
        self.assertIsNone(original["inventory"][0].get("sealing_profile"))


if __name__ == "__main__":
    unittest.main()
