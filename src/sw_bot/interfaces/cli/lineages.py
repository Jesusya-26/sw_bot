"""Preview and apply the pinned clan/genome bundle using a trusted superadministrator."""

import argparse
import asyncio
import json
import os
from pathlib import Path

import structlog
import yaml
from dotenv import load_dotenv

from sw_bot.application.errors import UnknownActorError
from sw_bot.application.policies import require_unblocked
from sw_bot.database.config import MultipleDBsConfig
from sw_bot.database.manager import PostgresConnectionManager
from sw_bot.database.repositories.identity import IdentityRepository
from sw_bot.interfaces.cli.catalog_import import staged_outputs
from sw_bot.modules.catalogs.admin_storage import fingerprint
from sw_bot.modules.catalogs.clan_source_bundle import build_clan_bundle
from sw_bot.modules.catalogs.lineage_import import import_lineages
from sw_bot.shared.errors.common import AccessDeniedError


async def run(  # pylint: disable=too-many-arguments
    *, config_path, catalog_root, telegram_id, decisions=None, apply=False, stage=None
):
    """Verify exact source files before entering a catalog application transaction."""
    bundle = build_clan_bundle(catalog_root)
    stored = json.loads((catalog_root / "clans.json").read_text(encoding="utf-8"))
    if fingerprint(bundle) != fingerprint(stored):
        raise ValueError("The generated lineage bundle differs from its pinned source annotations.")
    with config_path.open(encoding="utf-8") as stream:
        settings = yaml.safe_load(stream)
    database = MultipleDBsConfig(**settings["db"])
    manager = PostgresConnectionManager(database.master, None, structlog.get_logger("lineage-import"))
    try:
        async with manager.transaction() as connection:
            if not apply:
                await connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            actor = await IdentityRepository(connection).by_telegram_id(telegram_id, lock_user=apply)
            if actor is None:
                raise UnknownActorError()
            require_unblocked(actor)
            if not actor.is_superadmin:
                raise AccessDeniedError(actor.user_id, "shared_catalog")
            plan = await import_lineages(connection, actor, bundle, decisions, apply=apply)
            if stage is not None:
                stage(plan)
            return plan
    finally:
        await manager.shutdown()


class _ReportPublicationError(RuntimeError):
    """The transaction returned successfully before publishing its applied report failed."""


def _write_outputs(args, targets):
    """Reserve report files before entering the database and stage their contents before commit."""
    decisions = json.loads(args.decisions.read_text(encoding="utf-8")) if args.decisions else None
    with staged_outputs(targets) as temporary:

        def stage(result):
            """Store the lineage batch for explicit review before catalog changes are applied."""
            documents = [result] + ([result["decisions_template"]] if args.decisions is None else [])
            for path, document in zip(temporary, documents, strict=True):
                path.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        plan = asyncio.run(
            run(
                config_path=args.config_path,
                catalog_root=args.catalog_root,
                telegram_id=args.telegram_id,
                decisions=decisions,
                apply=args.apply,
                stage=stage,
            )
        )
        try:
            for path, target in zip(temporary, targets, strict=True):
                path.replace(target)
        except OSError as exc:
            if plan["applied"]:
                raise _ReportPublicationError() from exc
            raise
    return plan


def main(argv=None):
    """Write a reviewable plan; applying requires its explicit decision file."""
    load_dotenv(os.environ.get("ENVFILE", ".env"))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--telegram-id", type=int, required=True)
    parser.add_argument("--config-path", type=Path, default=Path(os.environ.get("CONFIG_PATH", "config.bot.yaml")))
    parser.add_argument("--catalog-root", type=Path, default=Path("data/catalogs"))
    parser.add_argument("--output", type=Path, default=Path("reports/lineage-import-plan.json"))
    parser.add_argument("--decisions", type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    if args.apply and args.decisions is None:
        parser.error("--apply requires a reviewed --decisions file")
    targets = [args.output, args.output.with_name(args.output.stem + "-decisions.json")]
    protected = {args.config_path.resolve(), *([args.decisions.resolve()] if args.decisions else [])}
    if args.output.suffix != ".json" or any(
        target.resolve() in protected or target.resolve().is_relative_to(args.catalog_root.resolve())
        for target in targets
    ):
        parser.error("Output must be a separate .json file outside source/configuration inputs.")
    if args.decisions is not None:
        targets = targets[:1]
    try:
        plan = _write_outputs(args, targets)
    except KeyboardInterrupt:
        return parser.exit(130, "Lineage import cancelled. Verify catalog state before retrying --apply.\n")
    except _ReportPublicationError:
        return parser.exit(1, "Database changes were applied, but the report could not be published.\n")
    except Exception:  # pylint: disable=broad-except
        # Database and configuration errors can contain credentials; their details stay private.
        return parser.exit(
            1,
            "Lineage import failed; check sources, decisions, configuration, and database access. "
            "Verify catalog state before retrying --apply.\n",
        )
    print(
        json.dumps(
            {"applied": plan["applied"], "summary": plan["summary"], "output": str(args.output)}, ensure_ascii=False
        )
    )
    return None


if __name__ == "__main__":
    main()
