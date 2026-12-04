"""Render the corrective sealing migration without application model metadata."""

import importlib.util
import io
import unittest
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def load_revision():
    """Load the corrective revision without starting Alembic's environment."""
    path = (
        Path(__file__).parents[2]
        / "src/sw_bot/database/migrations/versions/2026-10-19_b51c28f66045_mandatory_sealing_operation.py"
    )
    spec = importlib.util.spec_from_file_location("mandatory_sealing_operation_revision", path)
    revision = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(revision)
    return revision


def render_revision(direction):
    """Return executable PostgreSQL for one direction of the corrective revision."""
    output = io.StringIO()
    context = MigrationContext.configure(
        dialect_name="postgresql", opts={"as_sql": True, "literal_binds": True, "output_buffer": output}
    )
    with Operations.context(context):
        getattr(load_revision(), direction)()
    return output.getvalue()


class SealingOperationMigrationTests(unittest.TestCase):
    def test_corrective_revision_renders_upgrade_and_data_preserving_downgrade(self):
        revision = load_revision()
        self.assertEqual("a40b17e55034", revision.down_revision)
        for direction in ("upgrade", "downgrade"):
            with self.subTest(direction=direction):
                sql = render_revision(direction)
                self.assertTrue(sql.startswith("CREATE OR REPLACE FUNCTION inventory.validate_instance_capabilities()"))
                self.assertTrue(sql.rstrip().endswith("SELECT inventory.validate_structure();"))
        for module in (revision.inventory_sealing_operation_sql, revision.inventory_technique_basis_sql):
            self.assertFalse(sa.text(module.INSTANCE_SQL)._bindparams)  # pylint: disable=protected-access
