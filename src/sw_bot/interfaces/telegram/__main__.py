"""Telegram bot executable entrypoint."""

import asyncio
import os
from contextlib import AsyncExitStack
from pathlib import Path

import click
import structlog
import yaml
from dotenv import load_dotenv

from sw_bot.application.operations import OperationFactory
from sw_bot.bootstrap.runtime import create_runtime, runtime_lifespan
from sw_bot.config import SWBotConfig
from sw_bot.database.config import MultipleDBsConfig
from sw_bot.database.manager import PostgresConnectionManager
from sw_bot.interfaces.telegram.attachments_worker import run_cleanup
from sw_bot.interfaces.telegram.context import BotContext
from sw_bot.interfaces.telegram.factory import create_bot, create_dispatcher
from sw_bot.interfaces.telegram.notifications import run_worker, stop_worker
from sw_bot.interfaces.telegram.observability.client import TelegramClientTelemetry
from sw_bot.interfaces.telegram.observability.metrics import setup_metrics
from sw_bot.modules.administration.service import AdministrationService


@click.group()
def cli():
    "sw-bot service executable script"


@cli.command("config-example")
@click.option(
    "--config_path",
    envvar="CONFIG_PATH",
    default="config.bot.yaml",
    type=click.Path(dir_okay=False, path_type=Path),
    show_default=True,
    show_envvar=True,
    help="Path to YAML configuration file",
)
def get_config_example(config_path: Path) -> None:
    """Print the bot configuration example and exit when requested."""
    config = SWBotConfig.get_example()
    config.dump(config_path)


@cli.command("launch")
@click.option(
    "--config_path",
    envvar="CONFIG_PATH",
    default="config.bot.yaml",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    show_default=True,
    show_envvar=True,
    help="Path to YAML configuration file",
)
def launch(config_path: Path) -> None:
    """Run Telegram bot polling."""
    asyncio.run(_run(config_path))


@cli.command("bootstrap-superadmin")
@click.option(
    "--config_path",
    envvar="CONFIG_PATH",
    default="config.bot.yaml",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    show_default=True,
    help="YAML configuration containing database settings",
)
@click.option(
    "--telegram-id", type=click.IntRange(min=1), required=True, help="Telegram account ID to grant the initial role"
)
def bootstrap_superadmin(config_path: Path, telegram_id: int) -> None:
    """Grant the initial superadministrator role locally without starting the bot."""
    user_id = asyncio.run(_bootstrap_superadmin(config_path, telegram_id))
    click.echo(f"Superadministrator account: {user_id}; Telegram ID: {telegram_id}")


async def _bootstrap_superadmin(config_path: Path, telegram_id: int) -> int:
    """Provision the initial superadmin configured for this bot process."""
    with config_path.open(encoding="utf-8") as source:
        settings = yaml.safe_load(source)
    if not isinstance(settings, dict) or not isinstance(settings.get("db"), dict):
        raise click.ClickException("Configuration must contain a db mapping")
    config = MultipleDBsConfig(**settings["db"])
    manager = PostgresConnectionManager(config.master, None, structlog.get_logger("sw-bootstrap"))
    try:
        return await AdministrationService(OperationFactory(manager)).bootstrap_superadmin(telegram_id=telegram_id)
    finally:
        await manager.shutdown()


async def _run(config_path: Path) -> None:
    """Run the Telegram polling process and close its resources on shutdown."""
    config = SWBotConfig.load(config_path)
    runtime = create_runtime(config, service_name="sw-bot")
    async with runtime_lifespan(runtime, config.observability, service_name="sw-bot"):
        async with AsyncExitStack() as stack:
            bot = create_bot(config)
            stack.push_async_callback(bot.session.close)
            context = BotContext(config=config, runtime=runtime, metrics=setup_metrics())
            bot.session.middleware(TelegramClientTelemetry(context.metrics.telegram))
            dispatcher = create_dispatcher(context)
            worker = asyncio.create_task(
                run_worker(bot, runtime.services, runtime.logger, context.metrics.workers), name="notification-outbox"
            )
            stack.push_async_callback(stop_worker, worker)
            cleanup = asyncio.create_task(
                run_cleanup(runtime.services, runtime.logger, context.metrics.workers), name="attachment-cleanup"
            )
            stack.push_async_callback(stop_worker, cleanup)
            await runtime.logger.ainfo("telegram bot is starting")
            if config.bot.polling.drop_pending_updates:
                await bot.delete_webhook(drop_pending_updates=True)
            await dispatcher.start_polling(
                bot,
                polling_timeout=config.bot.polling.timeout,
                allowed_updates=(
                    config.bot.polling.allowed_updates
                    if config.bot.polling.allowed_updates is not None
                    else dispatcher.resolve_used_update_types()
                ),
                handle_signals=config.bot.polling.handle_signals,
                close_bot_session=False,
                tasks_concurrency_limit=config.bot.polling.tasks_concurrency_limit,
            )


def main() -> None:
    """Run the Telegram bot command line interface."""
    load_dotenv(os.environ.get("ENVFILE", ".env"))
    cli()  # pylint: disable=no-value-for-parameter


if __name__ == "__main__":
    main()
