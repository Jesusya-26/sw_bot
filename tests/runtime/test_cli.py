"""HTTP CLI selection is authoritative and does not leak environment changes."""

import os
import unittest
from pathlib import Path
from unittest.mock import patch

from click.testing import CliRunner

from sw_bot.config import SWAPIConfig
from sw_bot.interfaces.http import __main__ as http_cli


class HTTPCLITests(unittest.TestCase):
    def test_explicit_config_overrides_environment_and_restores_it_after_exit(self):
        config_path = Path(__file__).resolve()
        for previous in (None, "prior-configuration.yaml"):
            for fails in (False, True):
                with self.subTest(previous=previous, fails=fails), patch.dict(os.environ):
                    if previous is None:
                        os.environ.pop("CONFIG_PATH", None)
                    else:
                        os.environ["CONFIG_PATH"] = previous
                    observed = []
                    failure = RuntimeError("uvicorn failed")

                    def run_server(configuration):
                        observed.append((os.environ.get("CONFIG_PATH"), configuration))
                        if fails:
                            raise failure

                    with (
                        patch.object(SWAPIConfig, "load", return_value=SWAPIConfig.get_example()) as load,
                        patch.object(http_cli, "_run_uvicorn", side_effect=run_server) as run,
                    ):
                        result = CliRunner().invoke(http_cli.cli, ["launch", "--config_path", str(config_path)])

                    load.assert_called_once_with(config_path)
                    run.assert_called_once()
                    self.assertEqual(str(config_path), observed[0][0])
                    self.assertEqual(previous, os.environ.get("CONFIG_PATH"))
                    if previous is None:
                        self.assertNotIn("CONFIG_PATH", os.environ)
                    if fails:
                        self.assertNotEqual(0, result.exit_code)
                        self.assertIs(failure, result.exception)
                    else:
                        self.assertEqual(0, result.exit_code, result.output)

    def test_launch_passes_configured_reload_and_server_settings(self):
        config_path = Path(__file__).resolve()
        for reload_enabled in (False, True):
            with self.subTest(reload=reload_enabled):
                config = SWAPIConfig.get_example()
                config.api.uvicorn.reload = reload_enabled
                config.api.uvicorn.host = "127.0.0.2"
                config.api.uvicorn.port = 9001
                config.observability.logging.root_logger_level = "WARNING"
                with (
                    patch.object(SWAPIConfig, "load", return_value=config),
                    patch.object(http_cli, "_run_uvicorn") as run,
                ):
                    result = CliRunner().invoke(http_cli.cli, ["launch", "--config_path", str(config_path)])
                self.assertEqual(0, result.exit_code, result.output)
                run.assert_called_once_with(
                    {
                        "host": "127.0.0.2",
                        "port": 9001,
                        "forwarded_allow_ips": config.api.uvicorn.forwarded_allow_ips,
                        "log_level": "warning",
                        "access_log": False,
                        "reload": reload_enabled,
                    }
                )

    def test_uvicorn_runs_the_application_factory(self):
        with patch.object(http_cli.uvicorn, "run") as run:
            http_cli._run_uvicorn({"host": "127.0.0.1", "port": 9001, "reload": True})
        run.assert_called_once_with(
            "sw_bot.interfaces.http.factory:create_app",
            factory=True,
            host="127.0.0.1",
            port=9001,
            reload=True,
        )


if __name__ == "__main__":
    unittest.main()
