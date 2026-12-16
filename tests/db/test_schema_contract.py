"""Fast, database-free checks for the ORM schema contract and dossier fixture."""

import json
import unittest
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from sw_bot.database import models as _entities  # noqa: F401  # register ORM tables
from sw_bot.database.base import DeclarativeBase
from sw_bot.database.models._shared import ALL_SCHEMAS


class SchemaContractTest(unittest.TestCase):
    def setUp(self) -> None:
        self.metadata = DeclarativeBase.metadata

    def test_only_expected_postgresql_schemas_are_used(self) -> None:
        schemas = {table.schema for table in self.metadata.tables.values()}
        self.assertEqual(set(ALL_SCHEMAS), schemas)
        self.assertEqual(106, len(self.metadata.tables))

    def test_required_domain_tables_are_registered(self) -> None:
        expected = {
            "auth.telegram_users",
            "auth.village_admins",
            "auth.shinobipass_memberships",
            "auth.shinobipass_actions",
            "auth.shinobipass_content",
            "shinobi.dossier_appearances",
            "shinobi.characters",
            "shinobi.character_stats",
            "shinobi.combat_techniques",
            "shinobi.social_techniques",
            "shinobi.character_posts",
            "shinobi.teams",
            "shinobi.missions",
            "shinobi.battles",
            "inventory.item_templates",
            "inventory.inventory_items",
            "inventory.item_modifications",
            "inventory.dossier_puppets",
            "inventory.dossier_puppet_modules",
            "villages.villages",
            "villages.village_awareness",
            "villages.village_buildings",
            "villages.village_documents",
            "villages.building_staff",
            "villages.organization_members",
            "villages.village_changes",
            "villages.village_budget_transactions",
            "workflow.requests",
            "workflow.attachments",
            "workflow.character_profile_request_details",
            "workflow.character_registration_request_details",
            "workflow.inventory_request_items",
            "workflow.request_stat_effects",
            "workflow.request_inventory_effects",
            "workflow.request_village_budget_effects",
            "workflow.request_awareness_effects",
            "workflow.catalog_changes",
            "workflow.lineage_catalog_origins",
            "workflow.combat_technique_imports",
        }
        self.assertTrue(expected.issubset(self.metadata.tables))

    def test_publication_schedule_and_audience_are_separate_from_formatting(self):
        content = self.metadata.tables["auth.shinobipass_content"]
        self.assertIsInstance(content.c.entities.type, postgresql.JSONB)
        self.assertFalse(content.c.entities.nullable)
        self.assertFalse(content.c.audience.nullable)
        self.assertTrue(content.c.publish_at.type.timezone)
        self.assertTrue(content.c.queued_at.type.timezone)
        live = next(index for index in content.indexes if index.name == "shinobipass_live_feature")
        self.assertTrue(live.unique)
        self.assertEqual("removed_at IS NULL", str(live.dialect_options["postgresql"]["where"]))

    def test_one_active_character_index_is_partial_and_unique(self) -> None:
        character = self.metadata.tables["shinobi.characters"]
        index = next(item for item in character.indexes if item.name == "characters_one_active_per_user_idx")
        self.assertTrue(index.unique)
        self.assertEqual(["user_id"], [column.name for column in index.columns])
        self.assertEqual("is_active", str(index.dialect_options["postgresql"]["where"]))

    def test_request_header_has_typed_details_and_effects(self) -> None:
        request = self.metadata.tables["workflow.requests"]
        request_types = set(request.c.request_type.type.enums)
        self.assertEqual(
            {
                "character_profile",
                "character_registration",
                "post",
                "combat_technique",
                "social_technique",
                "inventory",
                "mission",
                "battle",
                "team",
                "building",
                "village_budget",
                "village_awareness",
                "manual_adjustment",
            },
            request_types,
        )

        child_tables = [
            table
            for table in self.metadata.tables.values()
            if table.schema == "workflow"
            and table.name
            not in {
                "requests",
                "dossier_sources",
                "workflow_drafts",
                "notification_outbox",
                "dossier_imports",
                "dossier_import_sources",
                "approved_dossiers",
                "request_payloads",
                "catalog_source_documents",
                "catalog_entry_origins",
                "catalog_changes",
                "lineage_catalog_origins",
                "combat_technique_imports",
                "attachments",
            }
        ]
        self.assertEqual(25, len(child_tables))
        for table in child_tables:
            request_id = table.c.request_id
            self.assertTrue(
                any(
                    foreign_key.target_fullname == "workflow.requests.request_id"
                    for foreign_key in request_id.foreign_keys
                ),
                table.fullname,
            )

    def test_json_columns_are_limited_to_evidence_and_fixed_structured_contracts(self) -> None:
        forbidden_schemas = {"rules", "audit", "economy", "gameplay", "techniques"}
        self.assertFalse(forbidden_schemas & {table.schema for table in self.metadata.tables.values()})

        json_columns = [
            f"{table.fullname}.{column.name}"
            for table in self.metadata.tables.values()
            for column in table.columns
            if isinstance(column.type, (sa.JSON, postgresql.JSONB))
        ]
        self.assertEqual(
            {
                # Telegram message entities retain UTF-16 offsets and formatting metadata.
                "auth.shinobipass_content.entities",
                "inventory.item_modifications.properties",
                # A validated stat-code map; current character values remain separate typed rows.
                "inventory.item_templates.equipped_stat_modifiers",
                # Validated IDs of additional owners for a unique catalog item.
                "inventory.item_templates.additional_user_ids",
                "workflow.workflow_drafts.payload",
                "workflow.dossier_imports.snapshot",
                "workflow.approved_dossiers.snapshot",
                "workflow.request_payloads.snapshot",
                # Validated ordered URL lists, rather than free-form profile documents.
                "shinobi.characters.origin_post_urls",
                # Versioned, validated presentation settings for the dossier editor.
                "shinobi.dossier_appearances.designs",
                "workflow.character_profile_request_details.origin_post_urls",
                "workflow.character_registration_request_details.origin_post_urls",
                "workflow.request_inventory_effects.changes",
                "workflow.request_inventory_effects.before_state",
                "workflow.request_inventory_effects.after_state",
                "workflow.request_feature_effects.expected_state",
                "workflow.request_technique_effects.changes",
                "workflow.request_technique_effects.expected_state",
                "workflow.notification_outbox.payload",
                "workflow.catalog_source_documents.payload",
                "workflow.catalog_entry_origins.candidate",
                "workflow.catalog_entry_origins.target_snapshot",
                "workflow.catalog_entry_origins.resolution",
                "workflow.catalog_changes.before",
                "workflow.catalog_changes.after",
                "workflow.lineage_catalog_origins.target_snapshot",
                "workflow.combat_technique_imports.snapshot",
                # Immutable administration receipts, rather than editable village data.
                "villages.village_changes.before",
                "villages.village_changes.after",
                "villages.village_changes.result",
                "shinobi.clans.abilities",
                "shinobi.clans.related_elements",
                "shinobi.elements.abilities",
                "shinobi.elements.stages",
            },
            set(json_columns),
        )

    def test_ability_lists_leave_membership_and_current_stage_in_typed_columns(self) -> None:
        for table_name, columns in (
            ("shinobi.clans", ("abilities", "related_elements")),
            ("shinobi.elements", ("abilities", "stages")),
        ):
            table = self.metadata.tables[table_name]
            for name in columns:
                with self.subTest(table=table_name, column=name):
                    column = table.c[name]
                    self.assertIsInstance(column.type, postgresql.JSONB)
                    self.assertFalse(column.nullable)
                    self.assertEqual("'[]'::jsonb", str(column.server_default.arg))
        membership = self.metadata.tables["shinobi.character_elements"]
        self.assertFalse(any(isinstance(column.type, sa.JSON) for column in membership.c))
        self.assertEqual({"character_id", "element_id"}, {column.name for column in membership.primary_key.columns})
        self.assertIsInstance(membership.c.stage_code.type, sa.String)
        self.assertEqual(64, membership.c.stage_code.type.length)
        self.assertTrue(membership.c.stage_code.nullable)

    def test_catalog_evidence_tables_are_independent_of_request_details(self) -> None:
        history = self.metadata.tables["workflow.catalog_changes"]
        origin = self.metadata.tables["workflow.lineage_catalog_origins"]
        combat_origin = self.metadata.tables["workflow.combat_technique_imports"]
        for table in (history, origin, combat_origin):
            self.assertNotIn("request_id", table.c)
            self.assertIn("created_at", table.c)
            self.assertNotIn("updated_at", table.c)
        self.assertTrue(history.c.before.nullable)
        self.assertFalse(history.c.after.nullable)
        self.assertFalse(origin.c.target_snapshot.nullable)
        self.assertEqual(
            {"workflow.catalog_source_documents.source_document_id"},
            {foreign.target_fullname for foreign in origin.c.source_document_id.foreign_keys},
        )
        self.assertTrue(all(foreign.ondelete == "RESTRICT" for foreign in origin.foreign_keys))
        self.assertTrue(
            any(constraint.name == "lineage_catalog_origins_source_code_key" for constraint in origin.constraints)
        )
        self.assertTrue(
            any(constraint.name == "lineage_catalog_origins_one_target" for constraint in origin.constraints)
        )

    def test_budget_transaction_keeps_signed_amount_and_both_balances(self) -> None:
        transaction = self.metadata.tables["villages.village_budget_transactions"]
        self.assertTrue(
            {
                "village_id",
                "amount_ryo",
                "balance_before_ryo",
                "balance_after_ryo",
                "category",
                "description",
                "request_id",
                "created_by",
                "created_at",
            }.issubset(transaction.c.keys())
        )


class DossierFixtureTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        path = Path(__file__).parents[1] / "fixtures" / "dossiers" / "synthetic_pair.json"
        cls.fixture = json.loads(path.read_text(encoding="utf-8"))

    def test_dossiers_are_integration_data_not_production_seed(self) -> None:
        self.assertFalse(self.fixture["production_seed"])
        self.assertEqual({"Акио Тачибана", "Мэй Сорано"}, {item["name"] for item in self.fixture["characters"]})

    def test_fixture_exercises_profile_statistics_and_nested_inventory(self) -> None:
        for character in self.fixture["characters"]:
            self.assertTrue(character["stats"])
            self.assertTrue(character["mission_statistics"])
            self.assertTrue(character["social_techniques"])
            self.assertTrue(character["inventory_examples"])
        self.assertTrue(any("parent" in item for item in self.fixture["characters"][0]["inventory_examples"]))

    def test_catalog_conflicts_are_explicit(self) -> None:
        conflicts = self.fixture["source_conflicts"]
        self.assertEqual(2, len(conflicts))
        self.assertTrue(all(item["character"] == "Мэй Сорано" for item in conflicts))


if __name__ == "__main__":
    unittest.main()
