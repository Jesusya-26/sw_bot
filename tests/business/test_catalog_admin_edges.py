"""Reject ambiguous batch data and validate database bounds before confirmation."""

import json
import unittest

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.modules.catalogs.admin_batch_parser import parse_batch
from sw_bot.modules.catalogs.admin_contract import normalize_definition
from sw_bot.modules.catalogs.admin_service import CatalogAdministrationService
from tests.business.storage import SqlManager


class CatalogAdminParserEdges(unittest.TestCase):
    def test_csv_extra_values_are_row_issues_and_original_values_remain_available(self):
        rows = parse_batch("item", "name;weight\nОшибка;1;лишнее\nПравильно;2")
        self.assertEqual(len(rows), 2)
        self.assertTrue(rows[0]["issues"])
        self.assertEqual(rows[0]["source_record"][None], ["лишнее"])
        self.assertEqual(rows[0]["source_record"]["weight"], "1")
        self.assertEqual(rows[1]["issues"], [])
        self.assertEqual(rows[1]["values"]["fields"]["name"], "Правильно")

    def test_json_ability_numbers_keep_json_types_while_sql_decimals_stay_exact(self):
        row = parse_batch(
            "clan", '[{"name":"Клан","abilities":[{"name":"Сила","description":"Текст","factor":0.25}]}]'
        )[0]
        self.assertIsInstance(row["values"]["fields"]["abilities"][0]["factor"], float)
        self.assertEqual(row["values"]["fields"]["abilities"][0]["factor"], 0.25)
        combat = parse_batch("combat", '[{"name":"Искра","activation_chakra_cost":1.00000000000000000000001}]')[0]
        self.assertEqual(combat["values"]["fields"]["activation_chakra_cost"], "1.00000000000000000000001")
        imprecise = parse_batch(
            "clan",
            '[{"name":"Клан","abilities":[{"name":"Сила","description":"Текст","factor":0.123456789012345678901}]}]',
        )[0]
        self.assertTrue(imprecise["issues"])

    def test_nonfinite_json_constants_are_rejected_before_staging(self):
        for literal in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(literal=literal), self.assertRaises(ApplicationValidationError):
                parse_batch(
                    "clan",
                    '[{"name":"Клан","abilities":[{"name":"Приём","description":"Текст","factor":' + literal + "}]}]",
                )

    def test_abilities_reject_non_json_values_and_nonfinite_nested_numbers(self):
        for value in (float("nan"), float("inf"), {1, 2}, object()):
            with self.subTest(value=repr(value)), self.assertRaises(ApplicationValidationError):
                normalize_definition(
                    "clan",
                    {
                        "fields": {
                            "name": "Клан",
                            "abilities": [{"name": "Способность", "description": "Текст", "factor": value}],
                        }
                    },
                )

    def test_unencodable_source_gets_a_readable_validation_error(self):
        with self.assertRaises(ApplicationValidationError):
            parse_batch("social", "Название: Техника\ud800")

    def test_numeric_fields_reject_rounding_and_preserve_exact_values(self):
        for value in ("0.0001", "1.0005", "NaN", "Infinity"):
            with self.subTest(value=value), self.assertRaises(ApplicationValidationError):
                normalize_definition("combat", {"fields": {"name": "Искра", "activation_chakra_cost": value}})
        result = normalize_definition("item", {"fields": {"name": "Игла", "weight": "0.001"}})
        self.assertEqual(result["fields"]["weight"], "0.001")
        combat = normalize_definition(
            "combat", {"fields": {"name": "Искра", "rank": "D", "chakra_control_required": "0.1"}}
        )
        self.assertEqual(combat["fields"]["activation_chakra_cost"], "7")
        self.assertEqual(combat["fields"]["chakra_control_required"], "0.1")

    def test_duplicate_flat_and_nested_fields_are_rejected_in_both_orders(self):
        for source in (
            '[{"name":"Первое","fields":{"name":"Второе"}}]',
            '[{"fields":{"name":"Первое"},"name":"Второе"}]',
        ):
            with self.subTest(source=source):
                self.assertTrue(parse_batch("social", source)[0]["issues"])

    def test_wrong_values_shape_and_type_shape_are_row_errors(self):
        for source in (
            '[{"values":[]}]',
            '[{"fields":null}]',
            '[{"name":"Техника","technique_type":["attack"]}]',
            '[{"name":"Техника","technique_type":{"value":"attack"}}]',
        ):
            with self.subTest(source=source):
                self.assertTrue(parse_batch("combat", source)[0]["issues"])

    def test_explicit_subtype_is_not_overwritten_by_a_conflicting_specific_type(self):
        rows = parse_batch("combat", '[{"name":"Техника","technique_type":"Лечение","technique_subtype":"sensory"}]')
        self.assertTrue(rows[0]["issues"])

    def test_json_escaped_invalid_unicode_is_rejected_before_draft_storage(self):
        with self.assertRaises(ApplicationValidationError):
            parse_batch("social", '[{"name":"\\ud800"}]')

    def test_postgres_integer_width_is_validated_before_preview(self):
        with self.assertRaises(ApplicationValidationError):
            normalize_definition(
                "item",
                {
                    "fields": {"name": "Сумка", "is_container": True},
                    "container_profile": {"storage_kind": "physical", "compartment_count": 2147483648},
                },
            )


class CatalogAdminCsvEdges(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.service = CatalogAdministrationService(OperationFactory(self.manager))
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(db.TelegramUser).values(user_id=1, telegram_id=101, is_superadmin=True))

    async def test_csv_id_updates_existing_entry_without_manual_remapping(self):
        entry = await self.service.save_entry(
            telegram_id=101, kind="social", values={"fields": {"name": "Убеждение", "description": "Раньше"}}
        )
        batch = await self.service.preview_batch(
            telegram_id=101,
            kind="social",
            source_text=f'entry_id;name;description\n{entry["entry_id"]};Убеждение;Теперь',
        )
        self.assertTrue(batch["can_apply"], batch["entries"][0]["issues"])
        self.assertEqual(batch["entries"][0]["operation"], "update")
        await self.service.apply_batch(telegram_id=101, batch_id=batch["batch_id"], expected_version=batch["version"])
        saved = await self.service.get_entry(telegram_id=101, kind="social", entry_id=entry["entry_id"])
        self.assertEqual(saved["values"]["fields"]["description"], "Теперь")

    async def test_new_csv_blank_numbers_and_booleans_remain_unknown(self):
        batch = await self.service.preview_batch(
            telegram_id=101,
            kind="item",
            source_text="name;weight;is_stackable;description\nНеизвестный предмет;;;Точное описание",
        )
        self.assertTrue(batch["can_apply"], batch["entries"][0]["issues"])
        result = await self.service.apply_batch(
            telegram_id=101, batch_id=batch["batch_id"], expected_version=batch["version"]
        )
        saved = await self.service.get_entry(telegram_id=101, kind="item", entry_id=result["entries"][0]["entry_id"])
        self.assertIsNone(saved["values"]["fields"]["weight"])
        self.assertIsNone(saved["values"]["fields"]["is_stackable"])
        self.assertEqual(saved["values"]["fields"]["description"], "Точное описание")

    async def test_csv_blank_cells_preserve_existing_numbers_booleans_and_description(self):
        entry = await self.service.save_entry(
            telegram_id=101,
            kind="item",
            values={"fields": {"name": "Бумага", "weight": "1.5", "is_stackable": True, "description": "Сохранить"}},
        )
        batch = await self.service.preview_batch(
            telegram_id=101,
            kind="item",
            source_text=f'entry_id;weight;is_stackable;description;category\n{entry["entry_id"]};;;;tool',
        )
        self.assertTrue(batch["can_apply"], batch["entries"][0]["issues"])
        self.assertEqual(batch["entries"][0]["source_record"]["description"], "")
        await self.service.apply_batch(telegram_id=101, batch_id=batch["batch_id"], expected_version=batch["version"])
        saved = await self.service.get_entry(telegram_id=101, kind="item", entry_id=entry["entry_id"])
        self.assertEqual(saved["values"]["fields"]["weight"], "1.5")
        self.assertIs(saved["values"]["fields"]["is_stackable"], True)
        self.assertEqual(saved["values"]["fields"]["description"], "Сохранить")
        self.assertEqual(saved["values"]["fields"]["category"], "tool")

    async def test_csv_explicit_unknown_tokens_still_clear_nullable_fields(self):
        entry = await self.service.save_entry(
            telegram_id=101,
            kind="item",
            values={"fields": {"name": "Бумага", "weight": "1.5", "is_stackable": True, "description": "Сохранить"}},
        )
        batch = await self.service.preview_batch(
            telegram_id=101,
            kind="item",
            source_text=f'entry_id;weight;is_stackable;description\n{entry["entry_id"]};null;не указано;null',
        )
        self.assertTrue(batch["can_apply"], batch["entries"][0]["issues"])
        await self.service.apply_batch(telegram_id=101, batch_id=batch["batch_id"], expected_version=batch["version"])
        saved = await self.service.get_entry(telegram_id=101, kind="item", entry_id=entry["entry_id"])
        for name in ("weight", "is_stackable", "description"):
            self.assertIsNone(saved["values"]["fields"][name])

    async def test_invalid_shape_in_one_row_keeps_other_rows_reviewable(self):
        batch = await self.service.preview_batch(
            telegram_id=101,
            kind="combat",
            source_text=json.dumps([{"values": []}, {"name": "Искра", "technique_type": "attack"}]),
        )
        self.assertEqual([entry["operation"] for entry in batch["entries"]], ["invalid", "create"])
        self.assertFalse(batch["can_apply"])


if __name__ == "__main__":
    unittest.main()
