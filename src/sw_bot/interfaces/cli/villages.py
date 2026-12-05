"""Preview a village source; apply only the reviewed plan's expected state."""

import argparse
import asyncio
import json
import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import structlog
import yaml
from dotenv import load_dotenv

from sw_bot.application.operations import OperationFactory
from sw_bot.bootstrap.storage import create_document_store
from sw_bot.config import MinioConfig
from sw_bot.database.config import MultipleDBsConfig
from sw_bot.database.manager import PostgresConnectionManager
from sw_bot.modules.villages.import_service import VillageImportService
from sw_bot.modules.villages.source_bundle import prepare_konoha


@contextmanager
def staged_report(target: Path) -> Iterator[Path]:
    """Reserve the report destination before making database changes."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if not target.is_file():
            raise ValueError("The report destination is not a file.")
        with target.open("r+b"):
            pass
    with tempfile.NamedTemporaryFile(prefix=".village-import-", dir=target.parent, delete=False) as stream:
        temporary = Path(stream.name)
    try:
        yield temporary
    finally:
        temporary.unlink(missing_ok=True)


async def run(  # pylint: disable=too-many-arguments
    *, config_path, telegram_id, bundle, member_bindings=None, expected_state=None, apply=False
):
    """Execute the selected village import operation with configured database access."""
    with config_path.open(encoding="utf-8") as stream:
        settings = yaml.safe_load(stream)
    database = MultipleDBsConfig(**settings["db"])
    manager = PostgresConnectionManager(database.master, None, structlog.get_logger("village-import"))
    documents = None
    try:
        # Preview requires neither object-store credentials nor a remote connection.
        if apply:
            documents = create_document_store(MinioConfig(**settings.get("storage", {})))
        service = VillageImportService(OperationFactory(manager), documents)
        arguments = {"telegram_id": telegram_id, "bundle": bundle, "member_bindings": member_bindings}
        if apply:
            return await service.apply(**arguments, expected_state=expected_state)
        return await service.preview(**arguments)
    finally:
        if documents is not None:
            await documents.aclose()
        await manager.shutdown()


def main(argv=None):
    """Parse arguments and run the requested village import operation."""
    load_dotenv(os.environ.get("ENVFILE", ".env"))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="Original Telegram export ZIP or JSON")
    parser.add_argument("--telegram-id", type=int, required=True)
    parser.add_argument("--config-path", type=Path, default=Path(os.environ.get("CONFIG_PATH", "config.bot.yaml")))
    parser.add_argument(
        "--member-bindings", type=Path, help="JSON object mapping exact source names to existing character IDs"
    )
    parser.add_argument("--plan", type=Path, help="Saved preview JSON containing expected_state; required for apply")
    parser.add_argument("--output", type=Path, default=Path("reports/village-import-plan.json"))
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    if args.apply and args.plan is None:
        parser.error("--apply requires a reviewed --plan file")
    inputs = (
        [args.source, args.config_path]
        + ([args.plan] if args.plan else [])
        + ([args.member_bindings] if args.member_bindings else [])
    )
    if args.output.suffix != ".json" or args.output.resolve() in {path.resolve() for path in inputs}:
        parser.error("Output must be a separate .json file outside source/configuration inputs.")
    applied = False
    try:
        bundle = prepare_konoha(args.source)
        bindings = json.loads(args.member_bindings.read_text(encoding="utf-8")) if args.member_bindings else None
        expected_state = None
        if args.apply:
            expected_state = json.loads(args.plan.read_text(encoding="utf-8"))["expected_state"]
            if not isinstance(expected_state, str) or len(expected_state) != 64:
                raise ValueError("A saved preview token is required")
        with staged_report(args.output) as temporary:
            result = asyncio.run(
                run(
                    config_path=args.config_path,
                    telegram_id=args.telegram_id,
                    bundle=bundle,
                    member_bindings=bindings,
                    expected_state=expected_state,
                    apply=args.apply,
                )
            )
            applied = result["applied"]
            temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            temporary.replace(args.output)
    except KeyboardInterrupt:
        parser.exit(130, "Village import cancelled. Verify village state before retrying --apply.\n")
    except Exception:  # pylint: disable=broad-except
        # Provider/database/config exceptions may contain credentials and stay private.
        message = (
            "Database changes were applied, but the report could not be published.\n"
            if applied
            else "Village import failed; check the source, saved plan, bindings, configuration and access. "
            "Verify village state before retrying --apply.\n"
        )
        parser.exit(1, message)
    print(
        json.dumps(
            {
                "applied": result["applied"],
                "already_applied": result["already_applied"],
                "counts": result["counts"],
                "conflicts": len(result["conflicts"]),
                "output": str(args.output),
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
