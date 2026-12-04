"""Explicit upkeep survives normalization, later edits, and catalog persistence."""

import unittest

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.interfaces.telegram.editor.fields import reference_choices_for
from sw_bot.modules.catalogs.admin_contract import field_specs, normalize_definition
from sw_bot.modules.catalogs.admin_service import CatalogAdministrationService
from sw_bot.modules.catalogs.service import CatalogService, resolve
from sw_bot.modules.catalogs.technique_rules import normalize_combat_values
from sw_bot.modules.catalogs.technique_taxonomy import validate_classification
from sw_bot.modules.catalogs.technique_views import resolve_technique_views
from sw_bot.modules.dossiers.contracts import DossierSnapshot
from sw_bot.modules.dossiers.editing import editable_fields, set_field
from sw_bot.modules.dossiers.parser import parse_dossier
from tests.business.storage import SqlManager


class TechniqueOverrideTests(unittest.TestCase):
    def test_legacy_derived_upkeep_remains_automatic_but_explicit_equal_value_is_manual(self):
        technique = {
            "kind": "combat",
            "name": "Режим",
            "rank": "E",
            "technique_type": "support",
            "technique_subtype": "mode",
            "maintenance_chakra_cost": "3",
        }
        legacy = DossierSnapshot.from_dict({"techniques": [technique]})
        self.assertIsNone(legacy.techniques[0]["maintenance_cost_override"])
        self.assertEqual("8", set_field(legacy, "techniques.0.rank", "A").techniques[0]["maintenance_chakra_cost"])
        explicit = DossierSnapshot.from_dict({"techniques": [{**technique, "maintenance_cost_override": "3"}]})
        self.assertEqual("3", set_field(explicit, "techniques.0.rank", "A").techniques[0]["maintenance_chakra_cost"])
        parsed = parse_dossier(
            "ИМЯ: Тест\nБоевые техники:\n• Режим [E] — Тип: Вспомогательная; Подтип: Режимы; Поддержание: 3."
        ).candidates[0]
        self.assertEqual("3", set_field(parsed, "techniques.0.rank", "A").techniques[0]["maintenance_chakra_cost"])

    def test_explicit_numeric_upkeep_wins_for_automatic_and_optional_techniques(self):
        for subtype in ("concealment", "cloning"):
            with self.subTest(subtype=subtype):
                values = normalize_combat_values(
                    {
                        "rank": "E",
                        "technique_type": "support",
                        "technique_subtype": subtype,
                        "maintenance_chakra_cost": "1",
                    }
                )
                self.assertEqual("1", values["maintenance_chakra_cost"])
                self.assertEqual("1", values["maintenance_cost_override"])
                edited = normalize_combat_values({**values, "rank": "S", "technique_subtype": "mode"})
                self.assertEqual("1", edited["maintenance_chakra_cost"])
                reset = normalize_combat_values({**edited, "maintenance_cost_override": None})
                self.assertEqual(10, reset["maintenance_chakra_cost"])

    def test_dossier_parser_retains_source_upkeep_and_editor_can_reset_it(self):
        snapshot = parse_dossier(
            "ИМЯ: Тест\nБоевые техники:\n• Перевоплощение [E] — "
            "Тип: Вспомогательная; Подтип: Сокрытие; Поддержание: 1."
        ).candidates[0]
        self.assertEqual("1", snapshot.techniques[0]["maintenance_chakra_cost"])
        self.assertEqual("1", snapshot.techniques[0]["maintenance_cost_override"])
        snapshot = set_field(snapshot, "techniques.0.rank", "A")
        self.assertEqual("1", snapshot.techniques[0]["maintenance_chakra_cost"])
        snapshot = set_field(snapshot, "techniques.0.maintenance_chakra_cost", "2")
        self.assertEqual("2", snapshot.techniques[0]["maintenance_chakra_cost"])
        snapshot = set_field(snapshot, "techniques.0.maintenance_chakra_cost", None)
        self.assertEqual("8", snapshot.techniques[0]["maintenance_chakra_cost"])
        self.assertNotIn("techniques.0.maintenance_cost_override", {x.path for x in editable_fields(snapshot)})

    def test_catalog_partial_updates_preserve_override_and_explicit_clear_resets(self):
        original = normalize_definition(
            "combat",
            {
                "fields": {
                    "name": "Перевоплощение",
                    "rank": "E",
                    "technique_type": "support",
                    "technique_subtype": "concealment",
                    "maintenance_chakra_cost": "1",
                }
            },
        )
        edited = normalize_definition("combat", {"fields": {"rank": "A"}}, before=original)
        self.assertEqual("1", edited["fields"]["maintenance_chakra_cost"])
        self.assertEqual("1", edited["fields"]["maintenance_cost_override"])
        reset = normalize_definition("combat", {"fields": {"maintenance_chakra_cost": None}}, before=edited)
        self.assertEqual("8", reset["fields"]["maintenance_chakra_cost"])
        self.assertIsNone(reset["fields"]["maintenance_cost_override"])
        specs = {spec["path"]: spec for spec in field_specs("combat")}
        self.assertFalse(specs["fields.maintenance_chakra_cost"]["readonly"])
        self.assertNotIn("fields.maintenance_cost_override", specs)

    def test_craft_is_compatible_with_every_explicit_combat_parent(self):
        for parent in ("attack", "defense", "support", "special"):
            with self.subTest(parent=parent):
                validate_classification(parent, "craft")
                snapshot = DossierSnapshot.from_dict(
                    {
                        "techniques": [
                            {
                                "kind": "combat",
                                "name": "Ремесло",
                                "technique_type": parent,
                                "technique_subtype": "craft",
                            }
                        ]
                    }
                )
                self.assertEqual(parent, snapshot.techniques[0]["technique_type"])


class TechniqueControlTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.service = CatalogAdministrationService(OperationFactory(self.manager))
        self.catalogs = CatalogService(OperationFactory(self.manager), None)
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(db.TelegramUser).values(user_id=1, telegram_id=101, is_superadmin=True))
            connection.execute(
                sa.insert(db.Element).values(
                    element_id=1, code="eye", name="Глаз", kind="kekkei_genkai", is_dojutsu=True
                )
            )
            connection.execute(
                sa.insert(db.StatType),
                [
                    {
                        "stat_type_id": 1,
                        "code": "yin_control",
                        "name": "Инь",
                        "kind": "chakra_control",
                        "element_id": None,
                        "sort_order": 1,
                    },
                    {
                        "stat_type_id": 2,
                        "code": "ninjutsu",
                        "name": "Ниндзюцу",
                        "kind": "skill",
                        "element_id": None,
                        "sort_order": 2,
                    },
                    {
                        "stat_type_id": 3,
                        "code": "eye_control",
                        "name": "Глаз",
                        "kind": "chakra_control",
                        "element_id": 1,
                        "sort_order": 3,
                    },
                ],
            )

    async def test_control_kind_is_a_named_picker_separate_from_numeric_level(self):
        specs = {spec["path"]: spec for spec in await self.service.describe_fields(telegram_id=101, kind="combat")}
        spec = specs["fields.chakra_control_stat_id"]
        self.assertEqual("chakra_control", spec["reference_kind"])
        self.assertEqual([{"label": "Инь", "value": 1}], spec["choices"])
        self.assertNotIn("fields.chakra_control_required", specs)
        rows = await self.catalogs.search_entries(telegram_id=101, kind="chakra_control", query="")
        self.assertEqual(["Инь"], [row["name"] for row in rows])

    async def test_invalid_control_kind_is_rejected_before_saving(self):
        for identifier in (2, 3):
            with self.subTest(identifier=identifier), self.assertRaises(ApplicationValidationError):
                await self.service.save_entry(
                    telegram_id=101,
                    kind="combat",
                    values={
                        "fields": {
                            "name": "Техника",
                            "chakra_control_stat_id": identifier,
                        }
                    },
                )
        entry = await self.service.save_entry(
            telegram_id=101,
            kind="combat",
            values={
                "fields": {
                    "name": "Техника",
                    "chakra_control_stat_id": 1,
                    "chakra_control_required": "3",
                }
            },
        )
        self.assertEqual(1, entry["values"]["fields"]["chakra_control_stat_id"])

    async def test_named_batch_input_and_source_metadata_resolve_only_explicit_control(self):
        entry = await self.service.save_entry(
            telegram_id=101,
            kind="combat",
            values={
                "fields": {
                    "name": "Техника",
                    "chakra_control_stat_id": "Инь",
                    "chakra_control_required": "3",
                }
            },
        )
        self.assertEqual(1, entry["values"]["fields"]["chakra_control_stat_id"])
        snapshot = parse_dossier(
            "ИМЯ: Тест\nБоевые техники:\n• Иллюзия [D] — Вид контроля чакры: Инь; Контроль чакры: 3."
        ).candidates[0]
        self.assertEqual("Инь", snapshot.techniques[0]["chakra_control_name"])
        async with self.manager.transaction() as connection:
            identifier = await resolve(
                connection,
                "combat",
                "Иллюзия",
                "techniques.0.name",
                {"techniques.0.name": {"create_new": True}},
                create=True,
                metadata={"chakra_control_name": "Инь", "chakra_control_required": "3"},
            )
            saved = (
                (
                    await connection.execute(
                        sa.select(db.CombatTechnique).where(db.CombatTechnique.combat_technique_id == identifier)
                    )
                )
                .mappings()
                .one()
            )
            self.assertEqual(1, saved["chakra_control_stat_id"])
            views = await resolve_technique_views(connection, [{"name": "Иллюзия", "kind": "combat"}])
            self.assertEqual("Инь", views[0]["catalog_entry"]["chakra_control_name"])
        services = type("Services", (), {"catalogs": self.catalogs})()
        choices = await reference_choices_for(services, 101, snapshot, "techniques.0.chakra_control_name")
        self.assertEqual([("Инь", "Инь")], choices)


if __name__ == "__main__":
    unittest.main()
