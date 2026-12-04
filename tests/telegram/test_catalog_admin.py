"""Catalog administration through persistent, revision-bound Telegram forms."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.bootstrap.services import create_services
from sw_bot.database import models as db
from sw_bot.interfaces.telegram.handlers import application, forms
from tests.business.documents import MemoryDocumentStore
from tests.business.storage import SqlManager
from tests.telegram.test_import_flow import Message


class CatalogAdminFlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.services = create_services(self.manager, documents=MemoryDocumentStore())
        self.message = Message()
        self.message.chat = SimpleNamespace(type="private", id=101)
        self.message.from_user = SimpleNamespace(id=101)
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.TelegramUser),
                [
                    {"user_id": 1, "telegram_id": 101, "is_superadmin": True},
                    {"user_id": 2, "telegram_id": 102, "is_superadmin": False},
                ],
            )
            connection.execute(sa.insert(db.Village).values(village_id=1, code="leaf", name="Коноха"))
            connection.execute(sa.insert(db.VillageAdmin).values(user_id=2, village_id=1))
            connection.execute(
                sa.insert(db.ItemTemplate).values(item_template_id=1, code="kunai", name="Кунай", weight=1)
            )

    def button(self, label):
        for row in self.message.answers[-1][1]["reply_markup"].inline_keyboard:
            for button in row:
                if button.text == label:
                    return button.callback_data
        raise AssertionError(f"Missing button {label!r}")

    async def callback(self, data, telegram_id=101):
        prefix, action, *parts = data.split(":")
        self.assertEqual(prefix, "sw")
        self.assertTrue(await forms.handle_form_callback(self.message, self.services, telegram_id, action, parts))

    async def choose(self, label):
        await self.callback(self.button(label))

    async def text(self, text):
        self.message.text = text
        state = await self.services.conversations.get(telegram_id=101)
        self.assertTrue(await forms.handle_form_message(self.message, self.services, 101, state))

    async def open_items(self):
        await self.callback("sw:catalog")
        await self.choose("Снаряжение")

    async def test_admin_menu_exposes_catalogs_only_to_superadmin(self):
        self.message.text = "Администрирование"
        self.message.chat = SimpleNamespace(type="private", id=101)
        self.message.from_user = SimpleNamespace(id=101)
        await application.on_message(self.message, self.services)
        self.assertEqual(self.button("Справочники"), "sw:catalog")
        self.message.from_user.id = 102
        await application.on_message(self.message, self.services)
        labels = [button.text for row in self.message.answers[-1][1]["reply_markup"].inline_keyboard for button in row]
        self.assertNotIn("Справочники", labels)
        with self.assertRaises(ApplicationValidationError):
            await self.callback("sw:catalog", telegram_id=102)

    async def test_edit_is_previewed_before_save_and_old_buttons_are_rejected(self):
        await self.open_items()
        await self.choose("Кунай")
        old = self.button("Вес и стоимость")
        await self.choose("Вес и стоимость")
        await self.choose("Вес единицы")
        await self.text("2,5")
        await self.choose("К карточке")
        await self.choose("Проверить и сохранить")
        preview = self.message.answers[-1][0]
        self.assertIn("1", preview)
        self.assertIn("2.5", preview)
        with self.manager.engine.connect() as connection:
            self.assertEqual(connection.execute(sa.select(db.ItemTemplate.weight)).scalar_one(), 1)
        await self.choose("Сохранить изменения")
        with self.manager.engine.connect() as connection:
            self.assertEqual(str(connection.execute(sa.select(db.ItemTemplate.weight)).scalar_one()), "2.500")
        with self.assertRaises(ConflictError):
            await self.callback(old)

    async def test_catalog_search_pages_keep_a_bounded_number_of_record_buttons(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.ItemTemplate),
                [{"code": f"item-{index}", "name": f"Предмет {index:02d}"} for index in range(15)],
            )
        await self.open_items()
        state = await self.services.conversations.get(telegram_id=101)
        entries = [value for value in state.payload["choices"] if isinstance(value, dict) and "entry_id" in value]
        self.assertLessEqual(len(entries), 6)
        await self.choose("Поиск по названию")
        await self.text("Кунай")
        self.assertIn(
            "Кунай",
            [button.text for row in self.message.answers[-1][1]["reply_markup"].inline_keyboard for button in row],
        )

    async def test_batch_preview_defers_creation_until_explicit_apply(self):
        await self.open_items()
        await self.choose("Массовая загрузка")
        await self.text(json.dumps([{"name": "Новый нож", "fields": {"code": "new-knife", "weight": 2}}]))
        self.assertIn("Новый нож", self.message.answers[-1][0])
        with self.manager.engine.connect() as connection:
            self.assertEqual(
                connection.execute(sa.select(sa.func.count()).select_from(db.ItemTemplate)).scalar_one(), 1
            )
        await self.choose("Проверить применение")
        await self.choose("Применить пакет")
        with self.manager.engine.connect() as connection:
            self.assertEqual(
                connection.execute(sa.select(sa.func.count()).select_from(db.ItemTemplate)).scalar_one(), 2
            )

    async def test_uploaded_json_reaches_batch_preview_without_persisting_catalog_rows(self):
        await self.open_items()
        await self.choose("Массовая загрузка")
        content = b'[{"name":"Knife","fields":{"code":"uploaded-knife","weight":2}}]'

        async def download(_document, *, destination):
            destination.write(content)

        self.message.text = None
        self.message.document = SimpleNamespace(file_name="catalog.json", file_size=len(content))
        self.message.bot = SimpleNamespace(download=download)
        await application.on_message(self.message, self.services)
        self.assertIn("Knife", self.message.answers[-1][0])
        self.assertIn(
            "Проверить применение",
            [button.text for row in self.message.answers[-1][1]["reply_markup"].inline_keyboard for button in row],
        )
        with self.manager.engine.connect() as connection:
            self.assertEqual(
                connection.execute(sa.select(sa.func.count()).select_from(db.ItemTemplate)).scalar_one(), 1
            )

    async def test_cancelled_field_input_returns_to_catalog_and_does_not_consume_later_text(self):
        await self.open_items()
        await self.choose("Кунай")
        await self.choose("Вес и стоимость")
        await self.choose("Вес единицы")
        state = await self.services.conversations.get(telegram_id=101)
        await application._cancel_input(self.message, self.services, 101, [str(state.draft_id), str(state.revision)])
        current = await self.services.conversations.get(telegram_id=101)
        self.message.text = "100"
        self.assertFalse(await forms.handle_form_message(self.message, self.services, 101, current))
        with self.manager.engine.connect() as connection:
            self.assertEqual(connection.execute(sa.select(db.ItemTemplate.weight)).scalar_one(), 1)
        with self.assertRaises(ConflictError):
            await application._cancel_input(
                self.message, self.services, 101, [str(state.draft_id), str(state.revision)]
            )

    async def test_upload_size_limit_rejects_an_oversized_file_before_download(self):
        await self.open_items()
        await self.choose("Массовая загрузка")
        self.message.text = None
        self.message.document = SimpleNamespace(file_name="catalog.json", file_size=11 * 1024 * 1024)
        self.message.bot = SimpleNamespace(download=AsyncMock())
        with self.assertRaises(ApplicationValidationError):
            await application.on_message(self.message, self.services)
        self.message.bot.download.assert_not_awaited()

    async def test_large_enum_is_paged_and_keeps_later_values_selectable(self):
        await self.open_items()
        await self.choose("Кунай")
        await self.choose("Основные параметры")
        await self.choose("Категория")
        state = await self.services.conversations.get(telegram_id=101)
        values = [value for value in state.payload["choices"] if value.get("action") == "value"]
        self.assertLessEqual(len(values), 7)  # Six enum values and an explicit nullable choice.
        await self.choose("Следующие значения")
        await self.choose("Оружие")
        state = await self.services.conversations.get(telegram_id=101)
        self.assertEqual(state.payload["values"]["fields"]["category"], "weapon")

    async def test_invalid_batch_row_can_be_corrected_without_a_catalog_write(self):
        await self.open_items()
        await self.choose("Массовая загрузка")
        await self.text(json.dumps([{"name": "Новый нож", "fields": {"code": "fixed-knife", "weight": "ошибка"}}]))
        await self.choose("Новый нож · исправить исходник")
        await self.choose("Изменить поля записи")
        await self.choose("Вес и стоимость")
        await self.choose("Вес единицы")
        await self.text("2")
        await self.choose("К карточке")
        await self.choose("Сохранить строку в пакет")
        self.assertIn("создать", self.message.answers[-1][0])
        with self.manager.engine.connect() as connection:
            self.assertEqual(
                connection.execute(sa.select(sa.func.count()).select_from(db.ItemTemplate)).scalar_one(), 1
            )
        await self.choose("Проверить применение")
        await self.choose("Применить пакет")
        with self.manager.engine.connect() as connection:
            self.assertEqual(
                connection.execute(sa.select(sa.func.count()).select_from(db.ItemTemplate)).scalar_one(), 2
            )

    async def test_saved_batch_can_be_resumed_after_reopening_catalogs(self):
        await self.open_items()
        await self.choose("Массовая загрузка")
        await self.text(json.dumps([{"name": "Новый нож", "fields": {"code": "resumed-knife"}}]))
        await self.callback("sw:catalog")
        await self.choose("Продолжить загрузку")
        await self.choose("text · 1 записей")
        self.assertIn("Новый нож", self.message.answers[-1][0])
        await self.choose("Проверить применение")
        self.assertIn("Новый нож", self.message.answers[-1][0])

    async def test_batch_match_requires_update_confirmation_with_the_targets_current_value(self):
        await self.open_items()
        await self.choose("Массовая загрузка")
        await self.text(json.dumps([{"name": "Кунай", "fields": {"weight": 3}}]))
        await self.choose("Кунай · выбрать соответствие")
        await self.choose("Обновить: Кунай")
        preview = self.message.answers[-1][0]
        self.assertIn("До: 1", preview)
        self.assertIn("После: 3", preview)
        with self.manager.engine.connect() as connection:
            self.assertEqual(connection.execute(sa.select(db.ItemTemplate.weight)).scalar_one(), 1)
        await self.choose("Да, обновить эту запись")
        await self.choose("Проверить применение")
        await self.choose("Применить пакет")
        with self.manager.engine.connect() as connection:
            self.assertEqual(connection.execute(sa.select(db.ItemTemplate.weight)).scalar_one(), 3)

    async def test_batch_update_confirmation_rejects_a_target_changed_since_preview(self):
        await self.open_items()
        await self.choose("Массовая загрузка")
        await self.text(json.dumps([{"name": "Кунай", "fields": {"weight": 3}}]))
        await self.choose("Кунай · выбрать соответствие")
        await self.choose("Обновить: Кунай")
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(db.ItemTemplate).where(db.ItemTemplate.item_template_id == 1).values(weight=4))
        with self.assertRaises(ConflictError):
            await self.choose("Да, обновить эту запись")
        with self.manager.engine.connect() as connection:
            self.assertEqual(connection.execute(sa.select(db.ItemTemplate.weight)).scalar_one(), 4)

    async def test_new_record_saves_the_generated_code_shown_in_its_preview(self):
        await self.open_items()
        await self.choose("Добавить запись")
        await self.choose("Основные параметры")
        await self.choose("Название")
        await self.text("Новый нож")
        await self.choose("К карточке")
        await self.choose("Проверить и сохранить")
        state = await self.services.conversations.get(telegram_id=101)
        reviewed_code = state.payload["values"]["fields"].get("code")
        self.assertTrue(reviewed_code)
        self.assertIn(reviewed_code, self.message.answers[-1][0])
        await self.choose("Сохранить изменения")
        with self.manager.engine.connect() as connection:
            saved_code = connection.execute(
                sa.select(db.ItemTemplate.code).where(db.ItemTemplate.name == "Новый нож")
            ).scalar_one()
        self.assertEqual(saved_code, reviewed_code)


if __name__ == "__main__":
    unittest.main()
