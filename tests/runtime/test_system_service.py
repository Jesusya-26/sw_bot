"""Health checks share the same data access contract across interfaces."""

import unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

from sw_bot.modules.system.service import ping_db


class FakeConnectionManager:
    def __init__(self, result=1, error=None):
        self.calls = []
        self.connection = SimpleNamespace(
            execute=AsyncMock(return_value=SimpleNamespace(scalar_one=lambda: result), side_effect=error)
        )

    @asynccontextmanager
    async def get_connection(self):
        self.calls.append("master")
        try:
            yield self.connection
        finally:
            self.calls.append("closed")

    @asynccontextmanager
    async def get_ro_connection(self):
        self.calls.append("readonly")
        try:
            yield self.connection
        finally:
            self.calls.append("closed")


class SystemServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_database_ping_uses_requested_connection_and_releases_it(self):
        for readonly, expected in ((False, "master"), (True, "readonly")):
            with self.subTest(readonly=readonly):
                manager = FakeConnectionManager()
                self.assertTrue(await ping_db(manager, readonly=readonly))
                self.assertEqual([expected, "closed"], manager.calls)
                query = manager.connection.execute.await_args.args[0]
                self.assertEqual("SELECT 1", str(query))

    async def test_unexpected_database_result_is_not_healthy(self):
        self.assertFalse(await ping_db(FakeConnectionManager(result=0), readonly=False))

    async def test_database_failure_propagates_and_releases_connection(self):
        failure = RuntimeError("database unavailable")
        manager = FakeConnectionManager(error=failure)
        with self.assertRaises(RuntimeError) as raised:
            await ping_db(manager, readonly=True)
        self.assertIs(failure, raised.exception)
        self.assertEqual(["readonly", "closed"], manager.calls)


if __name__ == "__main__":
    unittest.main()
