"""Verify the transaction boundary using an isolated in-memory SQL database."""

import unittest
from contextlib import asynccontextmanager
from unittest.mock import Mock, patch

from sqlalchemy import create_engine, text

from sw_bot.config import SWAPIConfig
from sw_bot.database.manager import PostgresConnectionManager


class TransactionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        with self.engine.begin() as connection:
            connection.execute(text("CREATE TABLE changes (id INTEGER PRIMARY KEY)"))
        self.manager = PostgresConnectionManager(
            master=SWAPIConfig.get_example().db.master,
            replicas=None,
            logger=Mock(),
        )

    def tearDown(self):
        self.engine.dispose()

    @asynccontextmanager
    async def connection(self):
        with self.engine.connect() as connection:

            class Adapter:
                @asynccontextmanager
                async def begin(self):
                    with connection.begin():
                        yield self

                async def execute(self, statement):
                    return connection.execute(statement)

            yield Adapter()

    def count_changes(self):
        with self.engine.connect() as connection:
            return connection.execute(text("SELECT count(*) FROM changes")).scalar_one()

    async def test_success_commits_the_whole_operation(self):
        with patch.object(self.manager, "get_connection", self.connection):
            async with self.manager.transaction() as connection:
                await connection.execute(text("INSERT INTO changes VALUES (1)"))
                await connection.execute(text("INSERT INTO changes VALUES (2)"))
        self.assertEqual(2, self.count_changes())

    async def test_failure_rolls_back_all_writes_and_propagates(self):
        failure = ValueError("second effect is invalid")
        with patch.object(self.manager, "get_connection", self.connection):
            with self.assertRaises(ValueError) as raised:
                async with self.manager.transaction() as connection:
                    await connection.execute(text("INSERT INTO changes VALUES (1)"))
                    raise failure
        self.assertIs(failure, raised.exception)
        self.assertEqual(0, self.count_changes())


if __name__ == "__main__":
    unittest.main()
