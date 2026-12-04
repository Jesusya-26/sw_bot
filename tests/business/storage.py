"""Adapter for exercising application SQL on a local synchronous SQLite database."""

# pylint: disable=too-few-public-methods

from contextlib import asynccontextmanager

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.compiler import compiles

from sw_bot.database import models  # noqa: F401  # pylint: disable=unused-import
from sw_bot.database.base import DeclarativeBase


@compiles(sa.BigInteger, "sqlite")
def bigint_as_integer(_type, _compiler, **_kw):
    return "INTEGER"


@compiles(postgresql.JSONB, "sqlite")
def jsonb_as_json(_type, _compiler, **_kw):
    return "JSON"


class SqlManager:
    def __init__(self, *, table_names: tuple[str, ...] | None = None):
        self.engine = sa.create_engine("sqlite:///:memory:")
        translated = {name: None for name in ("auth", "shinobi", "workflow", "inventory", "villages")}
        self.engine = self.engine.execution_options(schema_translate_map=translated)
        metadata = sa.MetaData()
        for table in DeclarativeBase.metadata.tables.values():
            copied = table.to_metadata(metadata)
            # SQLAlchemy's metadata copy drops conditional DDL; retain PostgreSQL-only checks.
            for original in table.constraints:
                if original._ddl_if is not None:  # pylint: disable=protected-access
                    next(check for check in copied.constraints if check.name == original.name)._ddl_if = (
                        original._ddl_if
                    )
            for column in copied.columns:
                if isinstance(column.server_default, sa.DefaultClause):
                    value = str(column.server_default.arg)
                    value = value.replace("now()", "CURRENT_TIMESTAMP").replace("::jsonb", "")
                    column.server_default = sa.DefaultClause(sa.text(value))
            for index in copied.indexes:
                where = index.dialect_options["postgresql"].get("where")
                if where is not None:
                    index.dialect_options["sqlite"]["where"] = where
        tables = [metadata.tables[name] for name in table_names] if table_names is not None else None
        metadata.create_all(self.engine, tables=tables)

    @asynccontextmanager
    async def transaction(self):
        with self.engine.begin() as connection:

            class Adapter:
                dialect = connection.dialect

                async def execute(self, statement, *args, **kwargs):
                    return connection.execute(statement, *args, **kwargs)

            yield Adapter()
