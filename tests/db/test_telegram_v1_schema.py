"""Contracts introduced for the persistent Telegram workflow."""

import ast
import hashlib
import importlib.util
import io
import unittest
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from sw_bot.database import models
from sw_bot.database.base import DeclarativeBase


class TelegramSchemaTests(unittest.TestCase):
    def test_initial_migration_is_independent_of_runtime_models(self):
        path = Path(__file__).parents[2] / "src/sw_bot/database/migrations/versions/2026-01-05_6cb5640d2376_init.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        imports = [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
        self.assertFalse(any("database.models" in name or name.endswith("database.base") for name in imports))

    def test_initial_revision_sql_matches_audited_baseline(self):
        """Fingerprint the PostgreSQL statements without DBAPI percent escaping."""
        path = Path(__file__).parents[2] / "src/sw_bot/database/migrations/versions/2026-01-05_6cb5640d2376_init.py"
        spec = importlib.util.spec_from_file_location("initial_migration", path)
        revision = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(revision)
        output = io.StringIO()
        context = MigrationContext.configure(
            dialect_name="postgresql",
            dialect_opts={"paramstyle": "named"},
            opts={
                "as_sql": True,
                "literal_binds": True,
                "output_buffer": output,
            },
        )
        with Operations.context(context):
            revision.upgrade()
        self.assertEqual(
            "89c4ab36392bbf6fc225e4204d66109adb66b3bc5039b25452d5d28f29ade0af",
            hashlib.sha256(output.getvalue().encode()).hexdigest(),
        )

    def test_forward_revision_has_no_accidental_bound_parameters(self):
        path = (
            Path(__file__).parents[2] / "src/sw_bot/database/migrations/versions/2026-10-17_e17a4c92b801_telegram_v1.py"
        )
        spec = importlib.util.spec_from_file_location("telegram_migration", path)
        revision = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(revision)
        for statement in (*revision._UPGRADE_STATEMENTS, *revision._DOWNGRADE_STATEMENTS):
            self.assertFalse(sa.text(statement)._bindparams, statement[:80])

    def test_persistent_workflow_models_are_registered(self):
        expected = {
            "workflow.dossier_sources",
            "workflow.workflow_drafts",
            "workflow.dossier_imports",
            "workflow.dossier_import_sources",
            "workflow.approved_dossiers",
            "workflow.request_payloads",
            "workflow.notification_outbox",
            "shinobi.wallet_transactions",
        }
        self.assertTrue(expected.issubset(DeclarativeBase.metadata.tables))

    def test_one_playable_character_and_profile_version(self):
        table = models.Character.__table__
        self.assertIn("creation_request_id", table.c)
        self.assertIn("profile_version", table.c)
        index = next((i for i in table.indexes if i.name == "characters_one_playable_per_user_idx"), None)
        self.assertIsNotNone(index)
        self.assertTrue(index.unique)
        self.assertEqual("status = 'active'", str(index.dialect_options["postgresql"]["where"]))

    def test_unknown_catalog_values_remain_nullable(self):
        for name in ("category", "weight", "pack_size", "is_stackable", "capacity"):
            with self.subTest(name=name):
                self.assertTrue(models.ItemTemplate.__table__.c[name].nullable)
        self.assertTrue(models.InventoryItem.__table__.c.condition.nullable)
        for name in ("rank", "technique_type", "activation_chakra_cost", "chakra_control_required", "description"):
            self.assertTrue(models.CombatTechnique.__table__.c[name].nullable)

    def test_missing_imported_numbers_do_not_become_zero(self):
        for model, names in (
            (models.CharacterStat, ("base_value", "bonus_value", "temporary_value")),
            (models.CharacterBattleStatistic, ("wins", "losses", "draws")),
            (models.CharacterMissionStatistic, ("success_count", "failure_count")),
            (models.CharacterCombatTechnique, ("training_posts",)),
            (models.CharacterReputation, ("value",)),
        ):
            for name in names:
                with self.subTest(model=model.__name__, name=name):
                    self.assertTrue(model.__table__.c[name].nullable)
                    self.assertIsNone(model.__table__.c[name].server_default)

    def test_social_technique_learning_state_is_preserved(self):
        self.assertIn("status", models.CharacterSocialTechnique.__table__.c)
        column = models.CharacterSocialTechnique.__table__.c.status
        self.assertTrue(column.nullable)
        self.assertEqual(["learning", "known", "sealed"], column.type.enums)
        self.assertIsNone(column.server_default)

    def test_class_removal_addresses_an_acquisition(self):
        self.assertIn("character_class_id", models.RequestClassEffect.__table__.c)
        self.assertIn("revoked_at", models.CharacterClass.__table__.c)

    def test_request_submission_is_idempotent(self):
        table = models.Request.__table__
        self.assertIn("submission_key", table.c)
        self.assertTrue(
            any(
                isinstance(c, sa.UniqueConstraint) and set(c.columns.keys()) == {"submitter_user_id", "submission_key"}
                for c in table.constraints
            )
        )


if __name__ == "__main__":
    unittest.main()
