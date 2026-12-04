"""Recovery and complete editing from compact catalog and batch screens."""

import json
import unittest

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.database import models as db
from tests.telegram import test_catalog_admin as flow_fixture


class CatalogAdminUsabilityTests(unittest.IsolatedAsyncioTestCase):
    setUp = flow_fixture.CatalogAdminFlowTests.setUp
    button = flow_fixture.CatalogAdminFlowTests.button
    callback = flow_fixture.CatalogAdminFlowTests.callback
    choose = flow_fixture.CatalogAdminFlowTests.choose
    text = flow_fixture.CatalogAdminFlowTests.text
    open_items = flow_fixture.CatalogAdminFlowTests.open_items

    async def start_update_batch(self):
        await self.open_items()
        await self.choose("Массовая загрузка")
        await self.text(json.dumps([{"entry_id": 1, "name": "Кунай", "fields": {"weight": 3}}]))

    async def test_item_card_is_compact_and_keeps_all_profile_fields_reachable(self):
        await self.open_items()
        await self.choose("Кунай")
        self.assertLessEqual(len(self.message.answers[-1][0].splitlines()), 18)
        self.assertIn("Вес единицы: 1", self.message.answers[-1][0])
        await self.choose("Марионетки и механизмы")
        await self.choose("Очки прочности")
        await self.text("5")
        state = await self.services.conversations.get(telegram_id=101)
        self.assertEqual(state.payload["values"]["puppet_component_profile"]["armor_points"], "5")

    async def test_selected_batch_target_can_be_reviewed_again_after_a_concurrent_edit(self):
        await self.start_update_batch()
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(db.ItemTemplate).where(db.ItemTemplate.item_template_id == 1).values(weight=4))
        await self.choose("Проверить применение")
        with self.assertRaises(ConflictError):
            await self.choose("Применить пакет")
        await self.choose("Назад к пакету")
        await self.choose("Кунай · обновить")
        await self.choose("Перепроверить выбранную запись")
        self.assertIn("До: 4", self.message.answers[-1][0])
        await self.choose("Да, обновить эту запись")
        await self.choose("Проверить применение")
        await self.choose("Применить пакет")
        with self.manager.engine.connect() as connection:
            self.assertEqual(connection.execute(sa.select(db.ItemTemplate.weight)).scalar_one(), 3)

    async def test_batch_field_editor_displays_existing_values_omitted_from_the_import_patch(self):
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(db.ItemTemplate).values(is_stackable=True, pack_size=5))
        await self.start_update_batch()
        await self.choose("Кунай · обновить")
        await self.choose("Изменить поля записи")
        await self.choose("Вес и стоимость")
        await self.choose("Количество за указанную цену")
        self.assertIn("Сейчас: 5", self.message.answers[-1][0])

    async def test_structurally_invalid_source_can_be_fixed_without_reentering_known_values(self):
        await self.open_items()
        await self.choose("Массовая загрузка")
        original = {"name": "Нож", "fields": {"code": "fixed-source", "weight": 2, "typo": True}}
        await self.text(json.dumps([original]))
        await self.choose("Запись 1 · исправить исходник")
        await self.choose("Исправить исходную запись")
        self.assertIn("fixed-source", self.message.answers[-1][0])
        await self.text(json.dumps({"name": "Нож", "fields": {"code": "fixed-source", "weight": 2}}))
        self.assertIn("Нож", self.message.answers[-1][0])
        self.assertIn("создать", self.message.answers[-1][0])
        state = await self.services.conversations.get(telegram_id=101)
        batch = await self.services.catalog_admin.get_batch(telegram_id=101, batch_id=state.payload["batch_id"])
        self.assertEqual(batch["entries"][0]["source_record"], original)
        self.assertNotIn("typo", batch["entries"][0]["corrected_source_record"]["fields"])
        await self.choose("Проверить применение")
        await self.choose("Применить пакет")
        with self.manager.engine.connect() as connection:
            self.assertEqual(
                connection.execute(
                    sa.select(db.ItemTemplate.weight).where(db.ItemTemplate.code == "fixed-source")
                ).scalar_one(),
                2,
            )

    async def test_raw_row_editor_rejects_duplicate_json_fields_before_staging(self):
        await self.start_update_batch()
        await self.choose("Кунай · обновить")
        await self.choose("Исправить исходную запись")
        state = await self.services.conversations.get(telegram_id=101)
        version = state.payload["batch_version"]
        with self.assertRaises(ApplicationValidationError):
            await self.text('{"name":"Кунай","fields":{"weight":2,"weight":3}}')
        batch = await self.services.catalog_admin.get_batch(telegram_id=101, batch_id=state.payload["batch_id"])
        self.assertEqual(batch["version"], version)

    async def test_original_batch_text_can_be_downloaded_after_editing_a_source_row(self):
        await self.open_items()
        await self.choose("Массовая загрузка")
        original = '[ { "name": "Нож", "fields": { "code": "source-proof", "weight": 2 } } ]\n'
        await self.text(original)
        await self.choose("Нож · создать")
        await self.choose("Исправить исходную запись")
        await self.text('{"name":"Нож","fields":{"code":"source-proof","weight":3}}')
        downloads = []

        async def answer_document(document, **_kwargs):
            downloads.append(document)

        self.message.answer_document = answer_document
        await self.choose("Скачать исходный текст")
        self.assertEqual(downloads[0].data.decode("utf-8"), original)
        self.assertTrue(downloads[0].filename.endswith(".txt"))

    async def test_all_legacy_name_matches_remain_selectable_across_pages(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.ItemTemplate),
                [{"code": f"duplicate-{index}", "name": "Кунай", "weight": index} for index in range(2, 10)],
            )
        await self.open_items()
        await self.choose("Массовая загрузка")
        await self.text(json.dumps([{"name": "Кунай", "fields": {"weight": 10}}]))
        await self.choose("Кунай · выбрать соответствие")
        await self.choose("Следующие совпадения")
        await self.choose("Вариант 8: Кунай")
        self.assertIn("До: 8", self.message.answers[-1][0])


if __name__ == "__main__":
    unittest.main()
