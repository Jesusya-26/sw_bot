"""Passive equipment bonuses use named, validated catalog fields."""

import unittest

import sqlalchemy as sa
from sqlalchemy.sql.functions import count as sql_count

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.database import models as db
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.equipment_stats import (
    format_equipped_stat_modifiers,
    parse_equipped_stat_modifiers,
    validate_equipped_stat_modifiers,
)
from sw_bot.modules.catalogs.import_storage import insert_target
from sw_bot.modules.catalogs.preparation_contract import field_value_is_valid
from sw_bot.modules.catalogs.service import resolve
from tests.business.test_catalog_administration import CatalogAdministrationFixture

CHOICES = [{"value": "agility", "label": "Ловкость"}, {"value": "perception", "label": "Восприятие"}]
ARMOR_PROPOSAL = {
    "catalog_kind": "special_order",
    "name": "Доспех",
    "description": "Доспех ограничивает подвижность владельца.",
    "category": "armor",
    "weight": "10",
    "is_wearable": True,
    "equipment_group": "armor",
    "is_container": False,
}


class EquipmentStatContractTests(unittest.TestCase):
    def test_editor_resolves_signed_values_by_name_and_formats_without_json(self):
        values = parse_equipped_stat_modifiers("Ловкость: -5\nВосприятие: +2", CHOICES)
        self.assertEqual({"agility": -5, "perception": 2}, values)
        self.assertEqual("Ловкость: -5\nВосприятие: +2", format_equipped_stat_modifiers(values, CHOICES))
        self.assertEqual({}, parse_equipped_stat_modifiers("нет", CHOICES))
        self.assertNotEqual(format_equipped_stat_modifiers(None, CHOICES), format_equipped_stat_modifiers({}, CHOICES))

    def test_editor_rejects_unknown_duplicate_and_noninteger_modifiers(self):
        for text in ("Ловкость: -1.5", "Ловкость: 2\nagility: 3", "Несуществующее: 1", "Ловкость: 2147483648", ""):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_equipped_stat_modifiers(text, CHOICES)

    def test_contract_rejects_json_arrays_booleans_nonfinite_values_and_invalid_keys(self):
        for value in (
            [],
            {"agility": True},
            {"agility": float("nan")},
            {"agility": -0.5},
            {"Bad code": 1},
            {"agility": "5"},
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_equipped_stat_modifiers(value)
        self.assertIsNone(validate_equipped_stat_modifiers(None))
        self.assertEqual({}, validate_equipped_stat_modifiers({}))

    def test_offline_import_accepts_only_typed_passive_modifiers(self):
        self.assertTrue(field_value_is_valid("item_template", "equipped_stat_modifiers", {"agility": -5}))
        self.assertTrue(field_value_is_valid("item_template", "equipped_stat_modifiers", {}))
        self.assertFalse(field_value_is_valid("item_template", "equipped_stat_modifiers", {"agility": True}))


class EquipmentStatAdministrationTests(CatalogAdministrationFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        with self.manager.engine.begin() as conn:
            conn.execute(
                sa.insert(db.StatType).values(
                    stat_type_id=1, code="agility", name="Ловкость", kind="talent", sort_order=1
                )
            )

    async def test_field_uses_named_stats_and_preserves_signed_values(self):
        fields = await self.service.describe_fields(telegram_id=101, kind="item")
        spec = next(field for field in fields if field["path"] == "fields.equipped_stat_modifiers")
        self.assertEqual("equipment_stats", spec["type"])
        self.assertEqual([{"value": "agility", "label": "Ловкость"}], spec["stat_choices"])
        entry = await self.service.save_entry(
            telegram_id=101,
            kind="item",
            values={
                "fields": {
                    "name": "Доспех",
                    "equipped_stat_modifiers": {"agility": -5},
                }
            },
        )
        self.assertEqual({"agility": -5}, entry["values"]["fields"]["equipped_stat_modifiers"])

    async def test_unknown_stat_codes_cannot_enter_catalog(self):
        with self.assertRaises(ApplicationValidationError):
            await self.service.save_entry(
                telegram_id=101,
                kind="item",
                values={
                    "fields": {
                        "name": "Ошибка",
                        "equipped_stat_modifiers": {"missing_stat": -5},
                    }
                },
            )

    async def test_empty_override_and_inherited_null_are_distinct(self):
        inherited = await self.service.save_entry(
            telegram_id=101, kind="item", values={"fields": {"name": "Наследует"}}
        )
        empty = await self.service.save_entry(
            telegram_id=101,
            kind="item",
            values={
                "fields": {
                    "name": "Не наследует",
                    "equipped_stat_modifiers": {},
                }
            },
        )
        self.assertIsNone(inherited["values"]["fields"]["equipped_stat_modifiers"])
        self.assertEqual({}, empty["values"]["fields"]["equipped_stat_modifiers"])

    async def test_offline_import_rejects_unknown_stat_references_before_inserting(self):
        async with self.manager.transaction() as connection:
            with self.assertRaises(ApplicationValidationError):
                await insert_target(
                    connection,
                    {
                        "kind": "item_template",
                        "code": "bad",
                        "name": "Ошибка",
                        "fields": {
                            "equipped_stat_modifiers": {"missing_stat": -5},
                        },
                    },
                )
        with self.manager.engine.connect() as connection:
            self.assertEqual(0, connection.execute(sa.select(sql_count()).select_from(db.ItemTemplate)).scalar_one())

    async def test_dossier_catalog_proposal_checks_modifiers_in_dry_run_and_creation(self):
        actor = await self.services.identity.get_actor(telegram_id=101)
        invalid_values = (
            ({"missing_stat": 1}, "catalogs.equipment_stats.validate_equipped_stat_references.text_01"),
            ([], "catalogs.equipment_stats.validate_equipped_stat_modifiers.text_01"),
            ({"agility": True}, "catalogs.equipment_stats.validate_equipped_stat_modifiers.text_03"),
            ({"agility": "5"}, "catalogs.equipment_stats.validate_equipped_stat_modifiers.text_03"),
        )
        for create in (False, True):
            for modifiers, reason in invalid_values:
                with self.subTest(create=create, modifiers=modifiers):
                    async with self.manager.transaction() as connection:
                        with self.assertRaises(ApplicationValidationError) as caught:
                            await resolve(
                                connection,
                                "item",
                                ARMOR_PROPOSAL["name"],
                                "inventory.0.template",
                                {
                                    "inventory.0.template": {
                                        "create_new": True,
                                        "metadata": {**ARMOR_PROPOSAL, "equipped_stat_modifiers": modifiers},
                                    },
                                },
                                actor=actor,
                                create=create,
                            )
                        self.assertIn(copy_text(reason), caught.exception.public_message)

    async def test_dossier_catalog_proposal_preserves_known_signed_modifiers(self):
        actor = await self.services.identity.get_actor(telegram_id=101)
        async with self.manager.transaction() as connection:
            resolutions = {
                "inventory.0.template": {
                    "create_new": True,
                    "metadata": {**ARMOR_PROPOSAL, "equipped_stat_modifiers": {"agility": -5}},
                }
            }
            self.assertIsNone(
                await resolve(
                    connection, "item", ARMOR_PROPOSAL["name"], "inventory.0.template", resolutions, actor=actor
                )
            )
            identifier = await resolve(
                connection,
                "item",
                ARMOR_PROPOSAL["name"],
                "inventory.0.template",
                resolutions,
                actor=actor,
                create=True,
            )
            value = (
                await connection.execute(
                    sa.select(db.ItemTemplate.equipped_stat_modifiers).where(
                        db.ItemTemplate.item_template_id == identifier,
                    )
                )
            ).scalar_one()
            self.assertEqual({"agility": -5}, value)
