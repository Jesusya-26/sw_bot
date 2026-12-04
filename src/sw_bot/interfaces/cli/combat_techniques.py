"""Compare and atomically load a locally curated combat technique bundle."""

import argparse
import asyncio
import json
import os
from pathlib import Path

import structlog
import yaml
from dotenv import load_dotenv

from sw_bot.database.config import MultipleDBsConfig
from sw_bot.database.manager import PostgresConnectionManager
from sw_bot.modules.catalogs.combat_import import import_combat_bundle, load_combat_bundle
from sw_bot.modules.catalogs.import_contract import read_json


async def run(config_path, bundle, *, apply=False, bindings=None, decisions=None):
    """Dispatch the combat catalog operation selected by the CLI arguments."""
    with config_path.open(encoding="utf-8") as stream:
        settings = yaml.safe_load(stream)
    database = MultipleDBsConfig(**settings["db"])
    manager = PostgresConnectionManager(database.master, None, structlog.get_logger("combat-import"))
    try:
        async with manager.transaction() as connection:
            if not apply:
                await connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            return await import_combat_bundle(connection, bundle, apply=apply, bindings=bindings, decisions=decisions)
    finally:
        await manager.shutdown()


def main(argv=None):
    """Parse the command line and run the selected combat catalog operation."""
    load_dotenv(os.environ.get("ENVFILE", ".env"))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, default=Path("data/catalogs/combat-techniques/normalized.json"))
    parser.add_argument("--config-path", type=Path, default=Path("deploy/configs/local.host.yaml"))
    parser.add_argument(
        "--bindings", type=Path, help="Explicit clan_key and character_key maps to existing database IDs"
    )
    parser.add_argument(
        "--decisions", type=Path, help="Reviewed updates pinned to the bundle and existing target snapshots"
    )
    parser.add_argument("--output", type=Path, default=Path("reports/technique-import-2026-10-24.json"))
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    protected = {args.bundle.resolve(), args.config_path.resolve()}
    if args.bindings:
        protected.add(args.bindings.resolve())
    if args.decisions:
        protected.add(args.decisions.resolve())
    if args.output.resolve() in protected or args.output.resolve().is_relative_to(args.bundle.resolve().parent):
        parser.error("Output must be separate from all import inputs.")
    try:
        bundle = load_combat_bundle(args.bundle)
        bindings = read_json(args.bindings) if args.bindings else None
        decisions = read_json(args.decisions) if args.decisions else None
        args.output.parent.mkdir(parents=True, exist_ok=True)
        # Check destination access before committing database writes.
        with args.output.open("a", encoding="utf-8"):
            pass
        report = asyncio.run(run(args.config_path, bundle, apply=args.apply, bindings=bindings, decisions=decisions))
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except Exception:  # pylint: disable=broad-except
        parser.exit(1, "Combat import failed: check the bundle, bindings, migration and database access.\n")
    print(f"Applied: {report['applied']}; counts: {report['summary']}")


if __name__ == "__main__":
    main()
