"""Offline migration and model contracts for explicit hereditary ability stages."""

import importlib.util
import io
import unittest
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations

from sw_bot.database import models as db


class ElementStageSchemaTests(unittest.TestCase):
    def test_model_fields_keep_unknown_character_stage_nullable(self):
        self.assertFalse(db.Element.__table__.c.is_dojutsu.nullable)
        self.assertFalse(db.Element.__table__.c.stages.nullable)
        self.assertTrue(db.CharacterElement.__table__.c.stage_code.nullable)
        self.assertIsNone(db.CharacterElement.__table__.c.stage_code.server_default)

    def test_migration_generates_upgrade_and_downgrade_without_bound_parameters(self):
        path = (
            Path(__file__).parents[2]
            / "src/sw_bot/database/migrations/versions/2026-10-20_g06b73ebb290_element_stages.py"
        )
        spec = importlib.util.spec_from_file_location("element_stages_revision", path)
        revision = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(revision)
        self.assertEqual(revision.down_revision, "f95a62daa189")
        for operation in (revision.upgrade, revision.downgrade):
            output = io.StringIO()
            context = MigrationContext.configure(
                dialect_name="postgresql", opts={"as_sql": True, "literal_binds": True, "output_buffer": output}
            )
            with Operations.context(context):
                operation()
            self.assertTrue(output.getvalue())
            self.assertNotIn("%(", output.getvalue())


if __name__ == "__main__":
    unittest.main()
