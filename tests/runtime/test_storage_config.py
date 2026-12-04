"""Storage configuration is shared, explicit, and safe to inspect."""

import unittest
from unittest.mock import patch

from sw_bot.config import MinioConfig, SWAPIConfig, SWBotConfig


class StorageConfigurationTests(unittest.TestCase):
    def test_both_transports_use_the_same_minio_contract(self):
        for config_type in (SWAPIConfig, SWBotConfig):
            with self.subTest(transport=config_type.__name__):
                config = config_type.get_example()
                self.assertIsInstance(config.storage, MinioConfig)
                self.assertEqual("shinobi-dossiers", config.storage.bucket)
                self.assertFalse(hasattr(getattr(config, "bot", None), "data_dir"))

    def test_credentials_are_resolved_without_appearing_in_repr(self):
        with patch.dict("os.environ", MINIO_ACCESS_KEY="test-account", MINIO_SECRET_KEY="test-secret"):
            config = MinioConfig()
        self.assertEqual("test-account", config.access_key.get_secret_value())
        self.assertEqual("test-secret", config.secret_key.get_secret_value())
        self.assertNotIn("test-account", repr(config))
        self.assertNotIn("test-secret", repr(config))

    def test_invalid_endpoint_or_timeout_fails_before_network_io(self):
        for kwargs in ({"endpoint": "https://minio:9000"}, {"connect_timeout": 0}, {"read_timeout": -1}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                MinioConfig(**kwargs)
