"""Reject known invalid report destinations before committing a lineage import."""

import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import uuid4

try:
    import sw_bot.interfaces.cli.lineages as lineages
except ModuleNotFoundError as error:
    if error.name != "sw_bot.interfaces.cli.lineages":
        raise
    raise unittest.SkipTest("requires the local lineages CLI") from error


class LineageImportOutputTests(unittest.TestCase):
    def test_output_directory_is_rejected_before_an_apply_can_commit(self):
        workspace = Path(__file__).resolve().parents[2]
        output = workspace / ".tmp" / f"lineage-report-{uuid4().hex}.json"
        self.assertTrue(output.resolve().is_relative_to(workspace))
        output.mkdir(parents=True)
        self.addCleanup(output.rmdir)
        operation = AsyncMock(return_value={"applied": True, "summary": {}, "decisions_template": {}})
        with (
            patch.object(lineages, "run", operation),
            patch.object(lineages, "load_dotenv"),
            patch.object(Path, "read_text", return_value="{}"),
        ):
            with self.assertRaises(SystemExit):
                lineages.main(
                    [
                        "--telegram-id",
                        "101",
                        "--apply",
                        "--decisions",
                        "reviewed-decisions.json",
                        "--output",
                        str(output),
                    ]
                )
        operation.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
