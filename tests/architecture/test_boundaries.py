"""Keep application logic importable independently of optional transports."""

import ast
import os
import subprocess
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PACKAGE_ROOT = PROJECT_ROOT / "src" / "sw_bot"


class DependencyBoundaryTests(unittest.TestCase):
    def test_core_packages_do_not_depend_on_transport_or_composition(self):
        forbidden = (
            "fastapi",
            "starlette",
            "aiogram",
            "sw_bot.interfaces",
            "sw_bot.bootstrap",
        )
        violations = []
        for package in ("shared", "database", "application", "modules"):
            for path in sorted((PACKAGE_ROOT / package).rglob("*.py")):
                # Alembic environment scripts are executable migration entrypoints.
                if "migrations" in path.parts:
                    continue
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
                for node in ast.walk(tree):
                    imports = []
                    if isinstance(node, ast.Import):
                        imports = [alias.name for alias in node.names]
                    elif isinstance(node, ast.ImportFrom):
                        if node.level:
                            module = ".".join(path.parent.relative_to(PACKAGE_ROOT.parent).parts)
                            parents = module.split(".")
                            base = parents[: len(parents) - node.level + 1]
                            imports = [".".join(base + ([node.module] if node.module else []))]
                            if node.module is None:
                                imports = [f"{imports[0]}.{alias.name}" for alias in node.names]
                        elif node.module:
                            imports = [node.module]
                    for imported in imports:
                        if any(imported == name or imported.startswith(name + ".") for name in forbidden):
                            violations.append(f"{path.relative_to(PROJECT_ROOT)}:{node.lineno}: {imported}")
        self.assertEqual([], violations, "\n".join(violations))

    def test_core_imports_need_no_transport_or_service_configuration(self):
        script = """
import importlib
import sys

for name in (
    'sw_bot.shared.errors',
    'sw_bot.database.models',
    'sw_bot.application.operations',
    'sw_bot.modules.identity.service',
    'sw_bot.modules.characters.service',
    'sw_bot.modules.system.service',
):
    importlib.import_module(name)

assert not any(
    name.split('.')[0] in {'fastapi', 'starlette', 'aiogram'}
    for name in sys.modules
), 'A core import loaded an optional transport'
"""
        self._run_isolated_import(script)

    def test_http_factory_import_does_not_build_an_application(self):
        script = """
import importlib
import sys
from unittest.mock import patch

with patch('sw_bot.config.SWAPIConfig.from_file', side_effect=AssertionError('Loaded configuration on import')):
    module = importlib.import_module('sw_bot.interfaces.http.factory')

assert callable(module.create_app)
assert not hasattr(module, 'app'), 'HTTP factory created a global application'
assert 'aiogram' not in sys.modules, 'HTTP factory imported the Telegram transport before app creation'
"""
        self._run_isolated_import(script)

    def _run_isolated_import(self, script):
        env = os.environ.copy()
        env.pop("CONFIG_PATH", None)
        env.pop("TELEGRAM_BOT_TOKEN", None)
        env["PYTHONPATH"] = str(PROJECT_ROOT / "src")
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=PROJECT_ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
