"""Preview or execute a verified legacy-to-MinIO document migration."""

import argparse
import asyncio
import os
from pathlib import Path

import structlog
import yaml
from dotenv import load_dotenv

from sw_bot.application.ports.documents import DocumentStorageError
from sw_bot.bootstrap.storage import create_document_store
from sw_bot.config import MinioConfig
from sw_bot.database.config import MultipleDBsConfig
from sw_bot.database.manager import PostgresConnectionManager
from sw_bot.integrations.files.migration import migrate_documents


async def run(config_path: Path, source_dir: Path, *, apply: bool) -> None:
    """Own maintenance connections without starting the bot, telemetry, or an HTTP listener."""
    with config_path.open(encoding="utf-8") as stream:
        settings = yaml.safe_load(stream)
    database = MultipleDBsConfig(**settings["db"])
    documents = create_document_store(MinioConfig(**settings.get("storage", {})))
    manager = PostgresConnectionManager(database.master, None, structlog.get_logger("storage-migration"))
    try:
        result = await migrate_documents(manager, documents, source_dir, apply=apply)
        print(f"Checked: {result.checked}; uploaded: {result.uploaded}; bytes: {result.byte_size}")
        if not apply:
            print("Preview only. Pause uploads, then rerun with --apply to copy the originals.")
    finally:
        await documents.aclose()
        await manager.shutdown()


def main() -> None:
    """Copy existing originals explicitly; retain local files and every database reference."""
    load_dotenv(os.environ.get("ENVFILE", ".env"))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config-path", type=Path, default=Path(os.environ.get("CONFIG_PATH", "config.bot.yaml")))
    parser.add_argument(
        "--source-dir", type=Path, required=True, help="Old DATA_DIR containing the documents subdirectory"
    )
    parser.add_argument(
        "--apply", action="store_true", help="Copy verified files; without this flag only validate originals"
    )
    arguments = parser.parse_args()
    try:
        asyncio.run(run(arguments.config_path, arguments.source_dir, apply=arguments.apply))
    except DocumentStorageError as exc:
        parser.exit(1, exc.public_message + "\n")
    except (OSError, ValueError, KeyError, TypeError):
        parser.exit(1, "Migration failed: check configuration, original files, and database metadata.\n")


if __name__ == "__main__":
    main()
