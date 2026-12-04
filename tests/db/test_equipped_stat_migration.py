"""The passive-equipment revision is autonomous and preserves inherited variants."""

import importlib.util
import io
import unittest
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.dialects import postgresql

from sw_bot.database.models import ItemTemplate

REVISION_PATH = Path(__file__).parents[2] / (
    "src/sw_bot/database/migrations/versions/2026-10-30_t39245888ec3_equipped_stat_modifiers.py"
)


def revision():
    spec = importlib.util.spec_from_file_location("equipped_stat_revision", REVISION_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def render_revision(direction):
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
        getattr(revision(), direction)()
    return output.getvalue()


class EquippedStatMigrationTests(unittest.TestCase):
    def test_nullable_json_map_matches_model_and_existing_head(self):
        column = ItemTemplate.__table__.columns.equipped_stat_modifiers
        self.assertTrue(column.nullable)
        self.assertIsNone(column.server_default)
        self.assertEqual("JSONB", str(column.type.compile(dialect=postgresql.dialect())))
        self.assertEqual("s28134777db2", revision().down_revision)
        sql = render_revision("upgrade")
        self.assertIn("ADD COLUMN equipped_stat_modifiers JSONB", sql)
        self.assertIn("item_templates_equipped_stat_modifiers_valid", sql)
        self.assertNotIn("sw_bot.database", REVISION_PATH.read_text(encoding="utf-8"))

    def test_seeds_are_passive_only_and_do_not_overwrite_or_duplicate_variant_values(self):
        sql = render_revision("upgrade")
        for name in ("Утяжелители", "Спортивный костюм", "Обычный тяжёлый доспех", "Тяжелый шлем", "Ястреб", "Филин"):
            self.assertIn(name, sql)
        self.assertIn("equipped_stat_modifiers IS NULL", sql)
        self.assertNotIn("Катана", sql)
        self.assertNotIn("ЧП стали", sql)
        self.assertNotIn("UPDATE shinobi.character_stats", sql)

    def test_downgrade_drops_only_new_equipment_contract(self):
        sql = render_revision("downgrade")
        self.assertIn("DROP COLUMN equipped_stat_modifiers", sql)
        self.assertIn("DROP FUNCTION inventory.valid_equipped_stat_modifiers", sql)
