"""Compare local catalog candidates with PostgreSQL and apply reviewed decisions explicitly."""

import argparse
import asyncio
import json
import os
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import structlog
import yaml
from dotenv import load_dotenv

from sw_bot.database.config import MultipleDBsConfig
from sw_bot.database.manager import PostgresConnectionManager
from sw_bot.modules.catalogs.import_contract import load_bundle, read_json


def output_paths(output: Path, sources: Path, annotations: Path, config: Path, decisions: Path | None) -> list[Path]:
    """Protect every input, including paths reached through a symlink, from all generated artifacts."""
    targets = [output, output.with_suffix(".md")]
    if decisions is None:
        targets.append(output.with_name(output.stem + "-decisions.json"))
    resolved = [target.resolve() for target in targets]
    protected = {config.resolve()}
    if decisions is not None:
        protected.add(decisions.resolve())
    folders = (sources.resolve(), annotations.resolve())
    if (
        output.suffix != ".json"
        or len(set(resolved)) != len(resolved)
        or protected.intersection(resolved)
        or any(target.is_relative_to(folder) for target in resolved for folder in folders)
    ):
        raise ValueError("Output must be a .json artifact separate from all input files and directories.")
    return targets


@contextmanager
def staged_outputs(targets: list[Path]) -> Iterator[list[Path]]:
    """Check destination access and reserve temporary files before opening a database transaction."""
    temporary = []
    try:
        for target in targets:
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                if not target.is_file():
                    raise ValueError("An output destination is not a file.")
                with target.open("r+b"):
                    pass
            with tempfile.NamedTemporaryFile(prefix=".catalog-import-", dir=target.parent, delete=False) as stream:
                temporary.append(Path(stream.name))
        yield temporary
    finally:
        for path in temporary:
            path.unlink(missing_ok=True)


def render_report(plan: dict) -> str:
    """Show actual database matches and counts without exposing connection settings."""

    def cell(value) -> str:
        """Render one preview column while escaping Markdown table separators."""
        return " ".join(str(value).split()).replace("\\", "\\\\").replace("|", "\\|")

    lines = [
        "# План импорта каталога",
        "",
        "Сравнение с БД: выполнено. " + ("Изменения применены." if plan["applied"] else "Изменения не применялись."),
        "",
        f"SHA-256 набора: `{plan['bundle_sha256']}`.",
        "",
        "; ".join(f"{cell(status)}: {count}" for status, count in sorted(plan["summary"].items())),
        "",
        "| Код | Вид | Название | Статус | Действие | Совпадения в БД | Причина |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for entry in plan["entries"]:
        matches = "; ".join(f"{match['target_id']}: {match['name']}" for match in entry["matches"])
        values = [
            entry["code"],
            entry["kind"],
            entry["name"],
            entry["status"],
            entry.get("decision", {}).get("action", "—"),
            matches,
            entry.get("reason", ""),
        ]
        lines.append("| " + " | ".join(cell(value) for value in values) + " |")
    return "\n".join(lines) + "\n"


async def run(
    config_path: Path,
    bundle: dict,
    decisions: dict | None = None,
    *,
    apply: bool = False,
    stage: Callable[[dict], None] | None = None,
) -> dict:
    """Own one consistent database transaction without initializing the bot or object storage."""
    # Keep the CLI importable while maintenance modules are loaded independently.
    from sw_bot.modules.catalogs.importer import import_catalog  # pylint: disable=import-outside-toplevel

    with config_path.open(encoding="utf-8") as stream:
        settings = yaml.safe_load(stream)
    database = MultipleDBsConfig(**settings["db"])
    manager = PostgresConnectionManager(database.master, None, structlog.get_logger("catalog-import"))

    async def compare(connection):
        """Compare incoming entries with the current database without applying the batch."""
        plan = await import_catalog(connection, bundle, decisions, apply=apply)
        plan["database_compared"] = True
        if stage is not None:
            stage(plan)
        return plan

    try:
        if apply:
            async with manager.transaction() as connection:
                return await compare(connection)
        async with manager.get_connection() as connection:
            async with connection.begin():
                await connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                return await compare(connection)
    finally:
        await manager.shutdown()


def main(argv: list[str] | None = None) -> None:
    """Prepare database-backed review files; write catalog rows only with reviewed decisions and --apply."""
    load_dotenv(os.environ.get("ENVFILE", ".env"))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sources", type=Path, default=Path("data/catalogs/sources"))
    parser.add_argument("--annotations", type=Path, default=Path("data/catalogs/annotations"))
    parser.add_argument("--decisions", type=Path, help="Reviewed decisions bound to the current catalog bundle")
    parser.add_argument("--output", type=Path, default=Path("reports/catalog-import-plan.json"))
    parser.add_argument("--config-path", type=Path, default=Path(os.environ.get("CONFIG_PATH", "config.bot.yaml")))
    parser.add_argument("--apply", action="store_true", help="Apply reviewed create/reuse/skip decisions atomically")
    args = parser.parse_args(argv)
    if args.apply and args.decisions is None:
        parser.error("--apply requires --decisions with a reviewed decision file.")
    try:
        targets = output_paths(args.output, args.sources, args.annotations, args.config_path, args.decisions)
    except ValueError as exc:
        parser.error(str(exc))
    try:
        bundle = load_bundle(args.sources, args.annotations)
        decisions = read_json(args.decisions) if args.decisions is not None else None
        with staged_outputs(targets) as temporary:

            def stage(plan):
                """Persist the requested catalog batch in the review queue."""
                plan["database_compared"] = True
                documents = [
                    json.dumps(plan, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    render_report(plan),
                ]
                if args.decisions is None:
                    documents.append(json.dumps(plan["decisions_template"], ensure_ascii=False, indent=2) + "\n")
                for path, document in zip(temporary, documents, strict=True):
                    path.write_text(document, encoding="utf-8")

            plan = asyncio.run(run(args.config_path, bundle, decisions, apply=args.apply, stage=stage))
            for path, target in zip(temporary, targets, strict=True):
                path.replace(target)
    except KeyboardInterrupt:
        parser.exit(130, "Catalog import cancelled.\n")
    except Exception:  # pylint: disable=broad-except
        # Database and YAML exceptions can contain credentials; never interpolate them here.
        parser.exit(1, "Catalog import failed: check snapshots, decisions, configuration, and database access.\n")
    print(f"Compared {len(plan['entries'])} candidates with the database. Applied: {plan['applied']}.")
    for target in targets:
        print(target)


if __name__ == "__main__":
    main()
