"""Import CLI protects evidence and writes review artifacts before committing work."""

import contextlib
import copy
import io
import json
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

try:
    import sw_bot.interfaces.cli.catalog_import as catalog_import
except ModuleNotFoundError as error:
    if error.name != "sw_bot.interfaces.cli.catalog_import":
        raise
    raise unittest.SkipTest("requires the local catalog_import CLI") from error


class CatalogImportCLITests(unittest.TestCase):
    def setUp(self):
        workspace = Path(__file__).resolve().parents[2]
        self.root = workspace / "dist" / "catalog-import-cli-tests" / uuid4().hex
        self.root.mkdir(parents=True)
        self.addCleanup(self.clean_directory)
        self.sources = self.root / "sources"
        self.annotations = self.root / "annotations"
        self.sources.mkdir()
        self.annotations.mkdir()
        self.config = self.root / "config.yaml"
        self.config.write_text("db: {}\n", encoding="utf-8")
        self.output = self.root / "reports" / "plan.json"
        self.plan = {
            "bundle_sha256": "a" * 64,
            "entries": [
                {
                    "code": "item-1",
                    "kind": "item_template",
                    "name": "A | blade\nname",
                    "status": "name_match",
                    "matches": [{"target_id": 17, "name": "Existing blade"}],
                    "reason": "Review | match",
                }
            ],
            "summary": {"name_match": 1},
            "decisions_template": {
                "schema_version": 1,
                "bundle_sha256": "a" * 64,
                "reviewed": False,
                "entries": {"item-1": {"action": "skip"}},
            },
            "applied": False,
        }

    def clean_directory(self):
        workspace = Path(__file__).resolve().parents[2]
        parent = (workspace / "dist" / "catalog-import-cli-tests").resolve()
        root = self.root.resolve()
        if root.parent != parent or not root.is_relative_to(workspace):
            raise ValueError("Test cleanup must remain inside its workspace directory.")
        paths = list(root.rglob("*"))
        if any(not path.resolve().is_relative_to(root) for path in paths):
            raise ValueError("Test cleanup encountered a path outside its directory.")
        for path in sorted(paths, key=lambda item: len(item.parts), reverse=True):
            if path.is_dir():
                path.rmdir()
            else:
                path.unlink()
        root.rmdir()

    def arguments(self, *extra):
        return [
            "--sources",
            str(self.sources),
            "--annotations",
            str(self.annotations),
            "--config-path",
            str(self.config),
            "--output",
            str(self.output),
            *extra,
        ]

    def invoke(self, arguments, *, failure=None):
        async def execute(_config, _bundle, _decisions, *, apply, stage):
            if failure:
                raise failure
            result = copy.deepcopy(self.plan)
            result["applied"] = apply
            stage(result)
            return result

        with (
            patch.object(catalog_import, "load_bundle", return_value={"entries": []}),
            patch.object(catalog_import, "run", execute),
            patch.object(catalog_import, "load_dotenv"),
            contextlib.redirect_stdout(io.StringIO()) as stdout,
            contextlib.redirect_stderr(io.StringIO()) as stderr,
        ):
            catalog_import.main(arguments)
        return stdout.getvalue(), stderr.getvalue()

    def test_dry_run_writes_plan_report_and_unreviewed_decisions(self):
        self.invoke(self.arguments())
        plan = json.loads(self.output.read_text(encoding="utf-8"))
        self.assertFalse(plan["applied"])
        self.assertTrue(plan["database_compared"])
        decisions = json.loads(self.output.with_name("plan-decisions.json").read_text(encoding="utf-8"))
        self.assertFalse(decisions["reviewed"])
        self.assertEqual({"item-1": {"action": "skip"}}, decisions["entries"])
        report = self.output.with_suffix(".md").read_text(encoding="utf-8")
        self.assertIn("A \\| blade name", report)
        self.assertIn("17: Existing blade", report)
        self.assertIn("name_match: 1", report)
        self.assertIn("БД: выполнено", report)

    def test_reviewed_decisions_are_read_without_replacing_any_template(self):
        decisions = self.root / "reviewed.json"
        decisions.write_text('{"reviewed":true}', encoding="utf-8")
        template = self.output.with_name("plan-decisions.json")
        template.parent.mkdir()
        template.write_text("keep previous template", encoding="utf-8")
        self.invoke(self.arguments("--decisions", str(decisions), "--apply"))
        self.assertEqual('{"reviewed":true}', decisions.read_text(encoding="utf-8"))
        self.assertEqual("keep previous template", template.read_text(encoding="utf-8"))
        self.assertTrue(json.loads(self.output.read_text(encoding="utf-8"))["applied"])

    def test_all_generated_outputs_are_protected_against_input_collisions(self):
        for path in [self.sources / "plan.json", self.annotations / "plan.json"]:
            with self.subTest(path=path), self.assertRaises(ValueError):
                catalog_import.output_paths(path, self.sources, self.annotations, self.config, None)
        with self.assertRaises(ValueError):
            catalog_import.output_paths(
                self.root / "config.json", self.sources, self.annotations, self.root / "config.md", None
            )
        with self.assertRaises(ValueError):
            catalog_import.output_paths(
                self.root / "plan.json", self.sources, self.annotations, self.root / "plan-decisions.json", None
            )
        with self.assertRaises(ValueError):
            catalog_import.output_paths(self.output, self.sources, self.annotations, self.config, self.output)

    def test_apply_requires_a_decision_file_before_connecting(self):
        with self.assertRaises(SystemExit) as raised, contextlib.redirect_stderr(io.StringIO()):
            self.invoke(self.arguments("--apply"))
        self.assertEqual(2, raised.exception.code)
        self.assertFalse(self.output.exists())

    def test_output_directory_collision_fails_before_database_work(self):
        self.output.parent.mkdir()
        self.output.mkdir()
        reached_database = False

        async def execute(*_args, **_kwargs):
            nonlocal reached_database
            reached_database = True
            raise AssertionError("Database must not be reached")

        with (
            patch.object(catalog_import, "run", execute),
            patch.object(catalog_import, "load_bundle", return_value={}),
            patch.object(catalog_import, "load_dotenv"),
            contextlib.redirect_stderr(io.StringIO()),
            self.assertRaises(SystemExit) as raised,
        ):
            catalog_import.main(self.arguments())
        self.assertEqual(1, raised.exception.code)
        self.assertFalse(reached_database)

    def test_database_errors_do_not_expose_credentials_or_leave_partial_artifacts(self):
        async def execute(*_args, **_kwargs):
            raise RuntimeError("postgresql://private:secret@example.invalid/db")

        with (
            patch.object(catalog_import, "load_bundle", return_value={}),
            patch.object(catalog_import, "run", execute),
            patch.object(catalog_import, "load_dotenv"),
            contextlib.redirect_stderr(io.StringIO()) as stderr,
            self.assertRaises(SystemExit) as raised,
        ):
            catalog_import.main(self.arguments())
        self.assertEqual(1, raised.exception.code)
        self.assertNotIn("secret", stderr.getvalue())
        self.assertFalse(self.output.exists())
        self.assertEqual([], list(self.output.parent.iterdir()))


if __name__ == "__main__":
    unittest.main()
