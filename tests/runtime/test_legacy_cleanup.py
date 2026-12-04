"""HTTP scaffolding must not expose demonstration or network-proxy endpoints."""

import os
import subprocess
import sys
import unittest
from pathlib import Path

from sw_bot.config import SWAPIConfig
from sw_bot.interfaces.http.factory import create_app

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class DebugDiagnosticsTests(unittest.TestCase):
    def test_debug_schema_does_not_expose_demonstration_endpoints(self):
        config = SWAPIConfig.get_example()
        config.api.debug = True

        application = create_app(config)
        debug_paths = {
            path: set(operations)
            for path, operations in application.openapi()["paths"].items()
            if path.startswith("/api/debug/")
        }

        self.assertEqual({}, debug_paths)

    def test_http_factory_is_importable_without_jwt_client_dependency(self):
        script = """
import importlib.abc
import sys

class UnavailableJWTClient(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == 'jose' or fullname.startswith('jose.'):
            raise ModuleNotFoundError('JWT client dependency is not installed')
        return None

sys.meta_path.insert(0, UnavailableJWTClient())
from sw_bot.interfaces.http.factory import create_app
from sw_bot.config import SWAPIConfig

config = SWAPIConfig.get_example()
config.api.debug = True
application = create_app(config)
assert '/health_check/ping' in application.openapi()['paths']
assert not any('/debug/' in path for path in application.openapi()['paths'])
"""
        env = os.environ.copy()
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
