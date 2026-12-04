"""Exercise model and corrective-migration slot checks without a live database."""

import importlib.util
import io
import re
import sqlite3
import unittest
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations

from sw_bot.database.models.inventory import InventoryItem

REVISION_PATH = (
    Path(__file__).parents[2]
    / "src/sw_bot/database/migrations/versions/2026-10-19_d73e40b88067_optional_equipment_slot.py"
)


def load_revision():
    spec = importlib.util.spec_from_file_location("optional_equipment_slot_revision", REVISION_PATH)
    revision = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(revision)
    return revision


def render_revision(direction):
    output = io.StringIO()
    context = MigrationContext.configure(
        dialect_name="postgresql", opts={"as_sql": True, "literal_binds": True, "output_buffer": output}
    )
    with Operations.context(context):
        getattr(load_revision(), direction)()
    return output.getvalue()


class EquipmentSlotSchemaTests(unittest.TestCase):
    def assert_slot_check(self, expression):
        # SQLite accepts the same standard SQL null predicates as PostgreSQL.
        with sqlite3.connect(":memory:") as connection:
            connection.execute(
                "CREATE TABLE inventory_items (location TEXT, parent_item_id INTEGER, equipment_slot TEXT, "
                f"CHECK ({expression}))"
            )
            for location, parent, slot, accepted in (
                ("equipped", None, None, True),
                ("equipped", None, "на шее", True),
                ("carried", None, None, True),
                ("storage", None, None, True),
                (None, 1, None, True),
                ("carried", None, "на шее", False),
                ("storage", None, "на шее", False),
                (None, 1, "на шее", False),
                ("equipped", 1, "на шее", False),
                (None, None, "на шее", False),
            ):
                with self.subTest(location=location, parent=parent, slot=slot, accepted=accepted):
                    insert = "INSERT INTO inventory_items VALUES (?, ?, ?)"
                    if accepted:
                        connection.execute(insert, (location, parent, slot))
                    else:
                        with self.assertRaises(sqlite3.IntegrityError):
                            connection.execute(insert, (location, parent, slot))

    def test_model_allows_unnamed_equipment_without_permitting_slots_on_other_placements(self):
        constraint = next(
            check
            for check in InventoryItem.__table__.constraints
            if check.name == "inventory_items_equipment_slot_valid"
        )
        self.assert_slot_check(str(constraint.sqltext))

    def test_corrective_migration_renders_a_check_with_the_same_placement_behavior(self):
        self.assertEqual("c62d39a77056", load_revision().down_revision)
        sql = render_revision("upgrade")
        match = re.search(r"ADD CONSTRAINT inventory_items_equipment_slot_valid CHECK \((.*?)\);", sql, re.DOTALL)
        self.assertIsNotNone(match, sql)
        self.assert_slot_check(match.group(1))

    def test_downgrade_refuses_to_invent_slots_for_existing_unnamed_equipment(self):
        sql = render_revision("downgrade")
        self.assertLess(sql.index("RAISE EXCEPTION"), sql.index("DROP CONSTRAINT"))
        self.assertIn("location = 'equipped' AND equipment_slot IS NULL", sql)


if __name__ == "__main__":
    unittest.main()
