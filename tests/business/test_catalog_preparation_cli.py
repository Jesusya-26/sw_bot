"""Exercise reproducible local previews and protect their input artifacts."""

import contextlib
import io
import json
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

try:
    from sw_bot.interfaces.cli.catalog import main
except ModuleNotFoundError as error:
    if error.name != "sw_bot.interfaces.cli.catalog":
        raise
    raise unittest.SkipTest("requires the local catalog CLI") from error

ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless((ROOT / "data/catalogs/sources/manifest.json").is_file(), "requires local catalog source files")
class CatalogPreparationCliTests(unittest.TestCase):
    def output_path(self):
        folder = ROOT / "dist/catalog-preview-tests"
        folder.mkdir(parents=True, exist_ok=True)
        output = folder / f"{uuid4().hex}.json"
        self.addCleanup(output.unlink, missing_ok=True)
        self.addCleanup(output.with_suffix(".md").unlink, missing_ok=True)
        return output

    def run_preview(self, output, *extra):
        with contextlib.redirect_stdout(io.StringIO()):
            main(
                [
                    "--sources",
                    str(ROOT / "data/catalogs/sources"),
                    "--annotations",
                    str(ROOT / "data/catalogs/annotations"),
                    "--output",
                    str(output),
                    *extra,
                ]
            )

    def test_preview_is_repeatable_and_does_not_claim_database_comparison(self):
        output = self.output_path()
        self.run_preview(output)
        first = output.read_bytes()
        self.run_preview(output)
        self.assertEqual(first, output.read_bytes())
        preview = json.loads(first)
        self.assertEqual(124, preview["summary"]["entry_count"])
        self.assertFalse(preview["baseline_compared"])
        self.assertIn("БД не сравнивалась", output.with_suffix(".md").read_text(encoding="utf-8"))

    def test_same_provided_bundle_matches_without_overwriting_it(self):
        baseline, output = self.output_path(), self.output_path()
        self.run_preview(baseline)
        original = baseline.read_bytes()
        self.run_preview(output, "--existing", str(baseline))
        self.assertEqual(original, baseline.read_bytes())
        self.assertEqual({"unchanged": 124}, json.loads(output.read_text(encoding="utf-8"))["summary"]["comparisons"])

    def test_existing_input_cannot_be_used_as_output(self):
        output = self.output_path()
        self.run_preview(output)
        original = output.read_bytes()
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            self.run_preview(output, "--existing", str(output))
        self.assertEqual(2, raised.exception.code)
        self.assertEqual(original, output.read_bytes())

    def test_provenance_manifest_cannot_be_overwritten(self):
        manifest = ROOT / "data/catalogs/sources/manifest.json"
        with patch.object(Path, "write_text") as write, contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as raised:
                self.run_preview(manifest)
            self.assertEqual(2, raised.exception.code)
            write.assert_not_called()
