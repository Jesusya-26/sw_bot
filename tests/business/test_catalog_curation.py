"""Keep derived equipment and public catalog fields aligned with reviewed rules."""

import unittest
from types import SimpleNamespace

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.database import models as db
from sw_bot.modules.catalogs.admin_contract import field_specs, normalize_definition
from sw_bot.modules.catalogs.stage_text import format_stage_text, parse_stage_text
from sw_bot.modules.economy.effect_handlers.classes import ClassHandler
from tests.business.test_catalog_administration import CatalogAdministrationFixture


class CatalogCurationContractTests(unittest.TestCase):
    def test_lineage_editor_has_plain_bonuses_and_no_source_json_fields(self):
        for kind in ("clan", "element"):
            with self.subTest(kind=kind):
                specs = {field["path"]: field for field in field_specs(kind)}
                self.assertIn("fields.bonuses", specs)
                self.assertEqual(specs["fields.bonuses"]["type"], "text")
                for hidden in ("abilities", "related_elements", "source_sha256", "source_url"):
                    self.assertNotIn("fields." + hidden, specs)
                self.assertFalse(any(field["type"] == "json" for field in specs.values()))

    def test_item_editor_exposes_strength_and_keeps_component_links_internal(self):
        editor_specs = {field["path"]: field for field in field_specs("item")}
        internal_specs = {field["path"]: field for field in field_specs("item", include_internal=True)}
        self.assertEqual(editor_specs["fields.armor_points"]["type"], "decimal")
        for path in ("fields.base_template_id", "fields.modifier_template_id"):
            self.assertNotIn(path, editor_specs)
            self.assertEqual(internal_specs[path]["reference_kind"], "item")

    def test_rank_costs_are_derived_in_admin_preview(self):
        value = normalize_definition(
            "combat",
            {
                "fields": {
                    "name": "Сокрытие",
                    "rank": "D",
                    "technique_type": "support",
                    "technique_subtype": "concealment",
                }
            },
        )
        self.assertEqual(value["fields"]["activation_chakra_cost"], "7")
        self.assertEqual(value["fields"]["maintenance_chakra_cost"], "4")

    def test_plain_stage_edit_preserves_identity_and_conditions(self):
        stages = [
            {
                "code": "tomoe_1",
                "name": "1 томоэ",
                "description": "До",
                "conditions": ["Условие"],
                "source": {"url": "https://example.test"},
            }
        ]
        rendered = format_stage_text(stages)
        self.assertEqual(rendered, "tomoe_1 | 1 томоэ | До")
        value = parse_stage_text("tomoe_1 | 1 томоэ | После", stages)
        self.assertEqual(value[0]["description"], "После")
        self.assertEqual(value[0]["conditions"], ["Условие"])
        self.assertNotIn("source", rendered)


class CatalogCurationSelectionTests(CatalogAdministrationFixture, unittest.IsolatedAsyncioTestCase):
    async def test_retired_class_is_hidden_from_choices_and_cannot_be_granted(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.ShinobiClass).values(
                    class_id=1, code="ranged_fighter", name="Боец дальнего боя", is_active=False
                )
            )
        choices = await self.services.catalogs.search_entries(telegram_id=101, kind="class")
        self.assertEqual(choices, [])
        async with self.manager.transaction() as connection:
            with self.assertRaises(ApplicationValidationError):
                await ClassHandler().project(
                    SimpleNamespace(connection=connection, lock=False), {"action": "add", "class_id": 1}
                )


if __name__ == "__main__":
    unittest.main()
