"""Verify that deployed processes read the same PostgreSQL settings."""

import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import yaml

from sw_bot.config import SWAPIConfig, SWBotConfig
from sw_bot.database.config import MultipleDBsConfig

DEPLOY_CONFIGS = Path(__file__).resolve().parents[2] / "deploy" / "configs"
DEPLOY_ENV = {
    "DB_USER": "deployed-role",
    "DB_NAME": "deployed-database",
    "DB_PASSWORD": "fake-password-with-@:%!",
    "TELEGRAM_BOT_TOKEN": "fixture",
    "MINIO_ACCESS_KEY": "fixture",
    "MINIO_SECRET_KEY": "fixture",
}


class DeploymentConfigurationTests(unittest.TestCase):
    """Cover both process configs and the database-only tools that read them."""

    def test_api_bot_and_database_only_commands_agree(self):
        """Resolve deployment database settings through either startup path."""
        for filename, config_type in (("api.yaml", SWAPIConfig), ("bot.yaml", SWBotConfig)):
            path = DEPLOY_CONFIGS / filename
            with self.subTest(path=path), patch.dict("os.environ", DEPLOY_ENV, clear=True):
                application = config_type.from_file(path)
                tool = MultipleDBsConfig(**yaml.safe_load(path.read_text(encoding="utf-8"))["db"])
                self.assertEqual(tool.master, application.db.master)
                self.assertEqual(DEPLOY_ENV["DB_USER"], tool.master.user)
                self.assertEqual(DEPLOY_ENV["DB_NAME"], tool.master.database)
                self.assertEqual(DEPLOY_ENV["DB_PASSWORD"], tool.master.password.get_secret_value())
                self.assertNotIn(DEPLOY_ENV["DB_PASSWORD"], repr(application))

    def test_local_literals_do_not_inherit_deployment_database_names(self):
        """Isolate local YAML that specifies a database and role directly."""
        path = DEPLOY_CONFIGS / "local.bot.yaml"
        with patch.dict("os.environ", DEPLOY_ENV, clear=True):
            configuration = SWBotConfig.from_file(path)
        self.assertEqual("sw_db", configuration.db.master.database)
        self.assertEqual("postgres", configuration.db.master.user)

    def test_api_and_bot_expose_their_deployed_telemetry_endpoints(self):
        """Check startup reads the intended Collector endpoints, scrape ports and file sinks."""
        for service, config_type, port in (("api", SWAPIConfig, 9090), ("bot", SWBotConfig, 9091)):
            path = DEPLOY_CONFIGS / f"{service}.yaml"
            with self.subTest(service=service), patch.dict("os.environ", DEPLOY_ENV, clear=True):
                configuration = config_type.from_file(path).observability
                self.assertEqual("json", configuration.logging.stderr_format)
                self.assertEqual(
                    [f"/app/logs/{service}.jsonl"], [sink.filename for sink in configuration.logging.files]
                )
                self.assertEqual("http://otel:4317", configuration.logging.exporter.endpoint)
                self.assertEqual("http://otel:4318/v1/traces", configuration.jaeger.endpoint)
                self.assertEqual(("0.0.0.0", port), (configuration.prometheus.host, configuration.prometheus.port))

    def test_missing_database_environment_is_rejected(self):
        """Explain invalid deployment configuration before opening a database connection."""
        path = DEPLOY_CONFIGS / "api.yaml"
        settings = yaml.safe_load(path.read_text(encoding="utf-8"))
        with patch.dict("os.environ", dict(DEPLOY_ENV, DB_NAME=""), clear=True):
            with self.assertRaisesRegex(ValueError, "DB_NAME"):
                MultipleDBsConfig(**settings["db"])

    def test_yaml_type_errors_cannot_enable_debug_or_split_proxy_addresses(self):
        """Require a YAML boolean and list instead of coercing string values."""
        path = DEPLOY_CONFIGS / "api.yaml"
        for field, value in (("debug", "false"), ("uvicorn.forwarded_allow_ips", "192.0.2.10")):
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            if field == "debug":
                data["api"][field] = value
            else:
                data["api"]["uvicorn"]["forwarded_allow_ips"] = value
            with self.subTest(field=field), patch.dict("os.environ", DEPLOY_ENV, clear=True):
                with self.assertRaises(ValueError):
                    SWAPIConfig.load(StringIO(yaml.safe_dump(data)))
