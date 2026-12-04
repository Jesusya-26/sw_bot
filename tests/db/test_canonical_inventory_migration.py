"""Canonical schema upgrades preserve receipts and refuse lossy rollback."""

import importlib.util
import io
import unittest
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def load_revision():
    path = (
        Path(__file__).parents[2]
        / "src/sw_bot/database/migrations/versions/2026-10-20_n73ce0f22867_canonical_inventory.py"
    )
    spec = importlib.util.spec_from_file_location("canonical_inventory_revision", path)
    revision = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(revision)
    return revision


class CanonicalInventoryMigrationTests(unittest.TestCase):
    def test_frozen_canonical_sql_has_no_accidental_bind_parameters(self):
        from sw_bot.database.migrations import inventory_canonical_sql

        for sql in (*inventory_canonical_sql.ATTRIBUTION_SQL, *inventory_canonical_sql.UPGRADE_SQL):
            self.assertFalse(sa.text(sql)._bindparams, sql[:150])

    def test_revision_renders_catalog_only_definitions_and_audit_guards(self):
        path = (
            Path(__file__).parents[2]
            / "src/sw_bot/database/migrations/versions/2026-10-20_n73ce0f22867_canonical_inventory.py"
        )
        self.assertTrue(path.exists(), "canonical inventory migration is missing")
        revision = load_revision()
        self.assertEqual(revision.down_revision, "m62bd9e11756")
        output = io.StringIO()
        context = MigrationContext.configure(
            dialect_name="postgresql",
            opts={
                "as_sql": True,
                "literal_binds": True,
                "output_buffer": output,
            },
        )
        with Operations.context(context):
            revision.upgrade()
            revision.downgrade()
        sql = output.getvalue()
        for fragment in (
            "DROP COLUMN custom_name",
            "DROP COLUMN custom_description",
            "DROP COLUMN unit_weight",
            "CREATE TABLE workflow.request_inventory_effects",
            "technique_owner_label",
            "active_inventory_items",
            "guard_request_child()",
            "pending",
            "FOR UPDATE",
            "canonical inventory downgrade would discard",
        ):
            self.assertIn(fragment, sql)


if __name__ == "__main__":
    unittest.main()
