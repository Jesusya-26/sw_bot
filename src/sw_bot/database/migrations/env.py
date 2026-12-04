# pylint: disable=wrong-import-position
"""Environment preparation for Alembic is performed here."""

import asyncio
import os
from logging.config import fileConfig
from pathlib import Path

import yaml
from alembic import context
from dotenv import load_dotenv
from sqlalchemy import URL, pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from sw_bot.database.base import DeclarativeBase
from sw_bot.database.config import MultipleDBsConfig
from sw_bot.database.models import *  # pylint: disable=wildcard-import,unused-wildcard-import

config = context.config
project_root = Path(config.config_file_name).resolve().parent if config.config_file_name else Path.cwd()
envfile_path = Path(os.environ.get("ENVFILE", project_root / ".env"))
if envfile_path.is_file():
    load_dotenv(envfile_path)


def load_database_url() -> URL:
    """Read only database settings; migrations do not depend on API or bot config."""
    arguments = context.get_x_argument(as_dictionary=True)
    config_path = Path(arguments.get("config_path") or os.environ.get("CONFIG_PATH") or project_root / "config.yaml")
    with config_path.open(encoding="utf-8") as source:
        settings = yaml.safe_load(source)
    if not isinstance(settings, dict) or not isinstance(settings.get("db"), dict):
        raise ValueError(f"Configuration must contain a 'db' mapping: {config_path}")
    database = MultipleDBsConfig(**settings["db"]).master
    return URL.create(
        "postgresql+asyncpg",
        username=database.user,
        password=database.password.get_secret_value(),
        host=database.host,
        port=database.port,
        database=database.database,
        query={"target_session_attrs": "read-write"},
    )


if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)
target_metadata = DeclarativeBase.metadata


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.
    """
    context.configure(
        url=load_database_url(),
        target_metadata=target_metadata,
        include_schemas=True,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    """Run Alembic revisions on the synchronous connection supplied by the async engine bridge."""
    context.configure(connection=connection, target_metadata=target_metadata, include_schemas=True)

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """In this scenario we need to create an Engine
    and associate a connection with the context.
    """

    connectable = create_async_engine(
        load_database_url(),
        poolclass=pool.NullPool,
    )

    try:
        async with connectable.connect() as connection:
            await connection.run_sync(do_run_migrations)
    finally:
        await connectable.dispose()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""

    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
