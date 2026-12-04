"""Keep PostgreSQL inventory failures actionable without exposing database details."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from asyncpg.exceptions import CheckViolationError, RaiseError, UniqueViolationError
from sqlalchemy.dialects.postgresql.asyncpg import AsyncAdapt_asyncpg_dbapi
from sqlalchemy.exc import DBAPIError

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.modules.dossiers.inventory_import import validate_materialized_inventory


def database_error(driver_error):
    """Mirror asyncpg's adapter and SQLAlchemy wrapping of the original failure."""
    adapted = AsyncAdapt_asyncpg_dbapi.IntegrityError(f"{type(driver_error)}: {driver_error}")
    adapted.sqlstate = driver_error.sqlstate
    try:
        raise adapted from driver_error
    except AsyncAdapt_asyncpg_dbapi.IntegrityError as cause:
        return DBAPIError("SELECT inventory.validate_structure()", {}, cause)


class InventoryDatabaseErrorTests(unittest.IsolatedAsyncioTestCase):
    async def public_error(self, error):
        connection = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"), execute=AsyncMock(side_effect=error))
        with self.assertRaises(ApplicationValidationError) as raised:
            await validate_materialized_inventory(SimpleNamespace(connection=connection))
        self.assertIs(error, raised.exception.__cause__)
        return raised.exception.public_message

    async def test_wrapped_projectile_failure_explains_the_catalog_factor(self):
        for error_type in (CheckViolationError, RaiseError):
            with self.subTest(error_type=error_type):
                message = await self.public_error(
                    database_error(error_type("projectile units are unknown or nonfinite"))
                )
                self.assertIn("пускового механизма", message)
                self.assertIn("вместимости на один предмет", message)
                self.assertIn("справочнике", message)
                self.assertNotIn("SELECT", message)
                self.assertNotIn("projectile", message)

    async def test_other_inventory_guard_retains_the_generic_message(self):
        message = await self.public_error(database_error(CheckViolationError("container 987 capacity exceeded")))
        self.assertIn("Инвентарь нарушает ограничения хранения или установки", message)
        self.assertNotIn("987", message)

    async def test_similar_projectile_message_does_not_match_the_known_guard(self):
        message = await self.public_error(
            database_error(CheckViolationError("projectile units are unknown or nonfinite: unexpected detail"))
        )
        self.assertIn("Инвентарь нарушает ограничения хранения или установки", message)

    async def test_unexpected_sqlstate_propagates_even_for_the_known_message(self):
        error = database_error(UniqueViolationError("projectile units are unknown or nonfinite"))
        connection = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"), execute=AsyncMock(side_effect=error))
        with self.assertRaises(DBAPIError) as raised:
            await validate_materialized_inventory(SimpleNamespace(connection=connection))
        self.assertIs(error, raised.exception)


if __name__ == "__main__":
    unittest.main()
