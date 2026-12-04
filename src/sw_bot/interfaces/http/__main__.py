"""Executable application entrypoint is defined here."""

import os
import typing as tp
from pathlib import Path

import click
import uvicorn
from dotenv import load_dotenv

from sw_bot.config import SWAPIConfig


@click.group()
def cli():
    "sw-api service executable script"


@cli.command("config-example")
@click.option(
    "--config_path",
    envvar="CONFIG_PATH",
    default="config.yaml",
    type=click.Path(dir_okay=False, path_type=Path),
    show_default=True,
    show_envvar=True,
    help="Path to YAML configuration file",
)
def get_config_example(config_path: Path):
    """Print the HTTP process configuration example and exit when requested."""
    config = SWAPIConfig.get_example()
    config.dump(config_path)


@cli.command("launch")
@click.option(
    "--config_path",
    envvar="CONFIG_PATH",
    default="config.yaml",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    show_default=True,
    show_envvar=True,
    help="Path to YAML configuration file",
)
def launch(
    config_path: Path,
):
    """
    Run the Shinobi Way backend HTTP interface.

    Performs configuration via config and command line + environment variables overrides.
    """
    config_path = config_path.resolve()
    config = SWAPIConfig.load(config_path)
    previous_config_path = os.environ.get("CONFIG_PATH")
    os.environ["CONFIG_PATH"] = str(config_path)
    try:
        _run_uvicorn(
            {
                "host": config.api.uvicorn.host,
                "port": config.api.uvicorn.port,
                "forwarded_allow_ips": config.api.uvicorn.forwarded_allow_ips,
                "log_level": config.observability.logging.root_logger_level.lower(),
                "access_log": False,
                "reload": config.api.uvicorn.reload,
            }
        )
    finally:
        if previous_config_path is None:
            os.environ.pop("CONFIG_PATH", None)
        else:
            os.environ["CONFIG_PATH"] = previous_config_path


def _run_uvicorn(configuration: dict[str, tp.Any]) -> None:
    """Start the HTTP process using the resolved server configuration."""
    uvicorn.run(
        "sw_bot.interfaces.http.factory:create_app",
        factory=True,
        **configuration,
    )


def main() -> None:
    """Run the API command line interface."""
    load_dotenv(os.environ.get("ENVFILE", ".env"))
    cli()  # pylint: disable=no-value-for-parameter


if __name__ == "__main__":
    main()
