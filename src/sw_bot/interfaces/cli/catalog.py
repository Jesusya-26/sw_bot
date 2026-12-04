"""Prepare catalog JSON and a human review report entirely from local snapshots."""

import argparse
import json
from pathlib import Path

from sw_bot.integrations.telegraph import load_article
from sw_bot.modules.catalogs.preparation import build_preview, render_report


def _read_json(path: Path):
    """Read a catalog bundle as strict JSON from the supplied path."""

    def reject_constant(value):
        """Reject non-finite numbers before they reach a catalog preview."""
        raise ValueError(f"Nonfinite JSON constant: {value}")

    return json.loads(path.read_text(encoding="utf-8"), parse_constant=reject_constant)


def main(argv: list[str] | None = None) -> None:
    """Generate review artifacts; this command deliberately has no database client."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sources", type=Path, default=Path("data/catalogs/sources"))
    parser.add_argument("--annotations", type=Path, default=Path("data/catalogs/annotations"))
    parser.add_argument("--existing", type=Path, help="Existing catalog snapshot or previous preview JSON")
    parser.add_argument("--output", type=Path, default=Path("reports/catalog-preview.json"))
    args = parser.parse_args(argv)
    try:
        sources = sorted(args.sources.glob("*.json"))
        sources = [source for source in sources if source.name != "manifest.json"]
        annotations = sorted(args.annotations.glob("*.json"))
        if not sources or not annotations:
            raise ValueError("Source snapshots and annotations are required.")
        inputs = {path.resolve() for path in (*sources, *annotations)}
        if args.existing:
            inputs.add(args.existing.resolve())
        report_path = args.output.with_suffix(".md")
        targets = {args.output.resolve(), report_path.resolve()}
        input_folders = (args.sources.resolve(), args.annotations.resolve())
        if (
            args.output.suffix != ".json"
            or targets & inputs
            or any(target.is_relative_to(folder) for target in targets for folder in input_folders)
        ):
            raise ValueError("Output must be a .json artifact separate from all input files.")
        existing = None
        if args.existing:
            snapshot = _read_json(args.existing)
            if snapshot.get("schema_version") != 1 or not isinstance(snapshot.get("entries"), list):
                raise ValueError("Expected a version 1 existing-catalog snapshot with entries.")
            existing = snapshot["entries"]
        preview = build_preview(
            [load_article(path) for path in sources], [_read_json(path) for path in annotations], existing=existing
        )
        rendered = render_report(preview)
        serialized = json.dumps(preview, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(serialized, encoding="utf-8")
        report_path.write_text(rendered, encoding="utf-8")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))
    print(f"Prepared {preview['summary']['entry_count']} candidates. No database changes.")
    print(args.output)
    print(report_path)


if __name__ == "__main__":
    main()
