"""Keep local test discovery complete and build cleanup away from runtime data."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def case_identifiers(suite):
    for case in suite:
        if isinstance(case, unittest.TestSuite):
            yield from case_identifiers(case)
        else:
            yield case.id()


class DeveloperToolingTests(unittest.TestCase):
    def test_clean_preserves_runtime_data_and_unrelated_artifacts(self):
        makefile = (PROJECT_ROOT / "Makefile").read_text(encoding="utf-8").splitlines()
        commands = []
        for line in makefile[makefile.index("clean:") + 1 :]:
            if not line.startswith("\t"):
                break
            command = line.strip()
            if command.startswith("python "):
                command = f'"{sys.executable}" {command[len("python ") :]}'
            commands.append(command)
        self.assertTrue(commands, "The clean target must have an executable recipe")

        with tempfile.TemporaryDirectory() as temporary:
            sandbox = Path(temporary)
            retained = (
                "dist/inventory-model-pg17/data/base/sentinel",
                "dist/backup/live.dump",
                "dist/notes.txt",
                "dist/another_project-0.1.0-py3-none-any.whl",
                "dist/sw_bot-0.1.0.json",
            )
            generated = (
                "dist/sw_bot-0.1.0-py3-none-any.whl",
                "dist/sw_bot-0.1.0.tar.gz",
                "build/lib/sw_bot/__init__.py",
            )
            for name in (*retained, *generated):
                path = sandbox / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"sentinel")

            for _ in range(2):
                for command in commands:
                    result = subprocess.run(
                        command, shell=True, cwd=sandbox, capture_output=True, text=True, timeout=30, check=False
                    )
                    self.assertEqual(0, result.returncode, result.stdout + result.stderr)
                for name in retained:
                    self.assertTrue((sandbox / name).is_file(), f"Cleanup removed retained file: {name}")
                    self.assertEqual(b"sentinel", (sandbox / name).read_bytes())
                for name in generated:
                    self.assertFalse((sandbox / name).exists(), f"Cleanup retained build output: {name}")
                self.assertFalse((sandbox / "build").exists())

    def test_project_root_discovers_nested_runtime_tests(self):
        loader = unittest.TestLoader()
        suite = loader.discover(str(PROJECT_ROOT), pattern=Path(__file__).name)
        self.assertEqual([], loader.errors)
        self.assertIn(
            "tests.runtime.test_developer_tools.DeveloperToolingTests."
            "test_clean_preserves_runtime_data_and_unrelated_artifacts",
            set(case_identifiers(suite)),
        )


if __name__ == "__main__":
    unittest.main()
