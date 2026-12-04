"""Keep the new inventory revision independent of mutable application metadata."""

import ast
import importlib.util
import io
import unittest
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


class InventoryMigrationTest(unittest.TestCase):
    def test_revision_renders_complete_frozen_sql_without_orm_imports(self):
        folder = Path(__file__).parents[2] / "src/sw_bot/database/migrations"
        path = folder / "versions/2026-10-18_b72f1e9c40a6_composite_inventory.py"
        sources = [path, *folder.glob("inventory_*_sql.py")]
        for source in sources:
            tree = ast.parse(source.read_text(encoding="utf-8"))
            imports = [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
            self.assertFalse(any("database.models" in name or name.endswith("database.base") for name in imports))
        spec = importlib.util.spec_from_file_location("composite_inventory_revision", path)
        revision = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(revision)
        self.assertEqual("f04b8a7329c1", revision.down_revision)
        output = io.StringIO()
        context = MigrationContext.configure(
            dialect_name="postgresql", opts={"as_sql": True, "literal_binds": True, "output_buffer": output}
        )
        with Operations.context(context):
            revision.upgrade()
            revision.downgrade()
        sql = output.getvalue()
        self.assertIn("CREATE TABLE inventory.contained_characters", sql)
        self.assertIn("composite inventory downgrade would discard data", sql)
        self.assertIn("DROP TABLE inventory.puppet_installations", sql)
        for module in (
            revision.inventory_tables_sql,
            revision.inventory_structure_sql,
            revision.inventory_capacity_sql,
        ):
            statements = (
                *getattr(module, "CREATE_SQL", ()),
                *getattr(module, "UPGRADE_SQL", ()),
                *getattr(module, "DOWNGRADE_SQL", ()),
            )
            for statement in statements:
                self.assertFalse(sa.text(statement)._bindparams, statement[:100])
