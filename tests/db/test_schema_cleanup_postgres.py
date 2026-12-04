"""Verify that the current PostgreSQL schema omits retired objects."""

import os
import unittest

import asyncpg

DSN = os.environ.get("SW_INVENTORY_TEST_URL")


@unittest.skipUnless(DSN, "requires SW_INVENTORY_TEST_URL pointing to a disposable migrated database")
class SchemaCleanupPostgresTests(unittest.IsolatedAsyncioTestCase):
    """Keep live inventory constraints while dropping unreferenced objects."""

    async def test_obsolete_objects_are_absent(self):
        """Check registered objects by name and confirm their active counterparts remain."""
        connection = await asyncpg.connect(DSN)
        try:
            absent = await connection.fetchrow(
                """
                SELECT to_regclass('shinobi.character_stat_totals_v') IS NULL AS old_view,
                       to_regprocedure('inventory.validate_retirement()') IS NULL AS old_validator
                """
            )
            self.assertTrue(all(absent), dict(absent))
            active = await connection.fetchrow(
                """
                SELECT to_regclass('inventory.active_inventory_items') IS NOT NULL AS inventory_view,
                       to_regprocedure('inventory.validate_structure_deferred()') IS NOT NULL AS structure_validator,
                       to_regprocedure('inventory.guard_retired_inventory()') IS NOT NULL AS retirement_guard
                """
            )
            self.assertTrue(all(active), dict(active))
        finally:
            await connection.close()
