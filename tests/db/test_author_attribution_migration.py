"""Render source-signature columns without applying changes to a database."""

import importlib.util
import io
import unittest
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations


class AuthorAttributionMigrationTests(unittest.TestCase):
    def test_revision_adds_nullable_labels_without_replacing_character_links(self):
        path = (
            Path(__file__).parents[2]
            / "src/sw_bot/database/migrations/versions/2026-10-19_c62d39a77056_author_attribution_labels.py"
        )
        spec = importlib.util.spec_from_file_location("author_attribution_revision", path)
        revision = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(revision)
        self.assertEqual("b51c28f66045", revision.down_revision)
        output = io.StringIO()
        context = MigrationContext.configure(dialect_name="postgresql", opts={"as_sql": True, "output_buffer": output})
        with Operations.context(context):
            revision.upgrade()
        sql = output.getvalue()
        self.assertIn("ALTER TABLE inventory.item_modifications ADD COLUMN author_label TEXT", sql)
        self.assertIn("ALTER TABLE inventory.sealed_techniques ADD COLUMN sealed_by_label TEXT", sql)
        self.assertNotIn("NOT NULL", sql)
        self.assertNotIn("DROP", sql)
        self.assertNotIn("character_id", sql)
