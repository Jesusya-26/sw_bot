"""Keep instance inventory migrations frozen and refuse destructive rollback."""

import ast
import importlib.util
import io
import unittest
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def load_revision():
    """Load the autonomous revision without starting Alembic's environment."""
    path = (
        Path(__file__).parents[2]
        / "src/sw_bot/database/migrations/versions/2026-10-18_f39a06d44023_instance_inventory_capabilities.py"
    )
    spec = importlib.util.spec_from_file_location("instance_inventory_revision", path)
    revision = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(revision)
    return revision


class InstanceInventoryMigrationTests(unittest.TestCase):
    def test_frozen_revision_renders_without_importing_application_models(self):
        folder = Path(__file__).parents[2] / "src/sw_bot/database/migrations"
        paths = [
            folder / "versions/2026-10-18_f39a06d44023_instance_inventory_capabilities.py",
            *folder.glob("inventory_instances*_sql.py"),
        ]
        for path in paths:
            imports = [
                node.module or ""
                for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
                if isinstance(node, ast.ImportFrom)
            ]
            self.assertFalse(any("database.models" in name or name.endswith("database.base") for name in imports))
        revision = load_revision()
        self.assertEqual("e28f95c33012", revision.down_revision)
        output = io.StringIO()
        context = MigrationContext.configure(
            dialect_name="postgresql", opts={"as_sql": True, "literal_binds": True, "output_buffer": output}
        )
        with Operations.context(context):
            revision.upgrade()
            revision.downgrade()
        sql = output.getvalue()
        for fragment in (
            "CREATE TABLE inventory.instance_sealing_profiles",
            "CREATE TABLE inventory.item_mount_hosts",
            "CREATE TABLE inventory.item_mount_installations",
            "nested sealing depth exceeds one level",
            "instance inventory downgrade would discard data",
        ):
            self.assertIn(fragment, sql)
        for module in (revision.inventory_instances_sql, revision.inventory_instances_tables_sql):
            for statement in (
                *getattr(module, "CREATE_SQL", ()),
                *getattr(module, "UPGRADE_SQL", ()),
                *getattr(module, "REMOVE_SQL", ()),
                *getattr(module, "DROP_SQL", ()),
            ):
                self.assertFalse(sa.text(statement)._bindparams, statement[:100])  # pylint: disable=protected-access
