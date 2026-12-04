"""Application configuration classes are defined here."""

from collections import OrderedDict
from dataclasses import MISSING, dataclass, field, fields, is_dataclass
from math import isfinite
from pathlib import Path
from types import NoneType, UnionType
from typing import Any, Literal, TextIO, Type, Union, get_origin
from urllib.parse import urlsplit

import yaml

from sw_bot.database.config import DBConfig, MultipleDBsConfig
from sw_bot.observability.config import (
    ExporterConfig,
    FileLogger,
    JaegerConfig,
    LoggingConfig,
    ObservabilityConfig,
    PrometheusConfig,
)
from sw_bot.shared.secrets import SecretStr, represent_secret_yaml


@dataclass
class CORSConfig:
    """Describe which origins, methods, headers and credentials the API accepts from browsers."""

    allow_origins: list[str] = field(default_factory=list)
    allow_methods: list[str] = field(default_factory=list)
    allow_headers: list[str] = field(default_factory=list)
    allow_credentials: bool = False


@dataclass
class UvicornConfig:
    """Configure the HTTP listener, reload mode and proxies trusted to forward request headers."""

    host: str
    port: int
    reload: bool = False
    forwarded_allow_ips: list[str] = field(default_factory=list)


@dataclass
class APIConfig:
    """Group HTTP server settings with API diagnostics and CORS policy."""

    uvicorn: UvicornConfig
    debug: bool
    cors: CORSConfig


AppConfig = APIConfig


BotParseMode = Literal["HTML", "Markdown", "MarkdownV2"]


@dataclass
class BotPollingConfig:
    """Configure Telegram polling, accepted update types and concurrent update limits."""

    timeout: int = 30
    allowed_updates: list[str] | None = None
    handle_signals: bool = True
    drop_pending_updates: bool = False
    tasks_concurrency_limit: int | None = None


@dataclass
class BotConfig:
    """Bind the bot token and default message parsing rules to polling settings."""

    token: SecretStr
    default_parse_mode: BotParseMode | None = "HTML"
    polling: BotPollingConfig = field(default_factory=BotPollingConfig)

    def __post_init__(self):
        """Wrap the Telegram token and construct typed polling settings from a YAML mapping."""
        self.token = SecretStr(self.token)
        if isinstance(self.polling, dict):
            self.polling = BotPollingConfig(**dict(self.polling))


@dataclass
class MinioConfig:  # pylint: disable=too-many-instance-attributes
    """Private S3 storage shared by the API and bot; credentials belong to an application account."""

    endpoint: str = "localhost:9000"
    bucket: str = "shinobi-dossiers"
    access_key: SecretStr = field(default_factory=lambda: SecretStr("!env(MINIO_ACCESS_KEY)"))
    secret_key: SecretStr = field(default_factory=lambda: SecretStr("!env(MINIO_SECRET_KEY)"))
    secure: bool = True
    region: str = "us-east-1"
    prefix: str = "documents"
    connect_timeout: float = 5.0
    read_timeout: float = 30.0

    def __post_init__(self) -> None:
        """Wrap storage credentials and validate the endpoint and timeout ranges before startup."""
        self.access_key = SecretStr(self.access_key)
        self.secret_key = SecretStr(self.secret_key)
        endpoint = urlsplit("//" + self.endpoint)
        if not endpoint.hostname or endpoint.path or endpoint.query or endpoint.fragment or endpoint.username:
            raise ValueError("MinIO endpoint must be a host with an optional port, without a URL scheme")
        if endpoint.port is not None and not 1 <= endpoint.port <= 65535:
            raise ValueError("Invalid MinIO endpoint port")
        for timeout in (self.connect_timeout, self.read_timeout):
            if isinstance(timeout, bool) or not isfinite(timeout) or not 0 < timeout <= 300:
                raise ValueError("MinIO timeouts must be finite values between 0 and 300 seconds")


class _ConfigDumper(yaml.SafeDumper):
    """Preserve configuration field order and indent YAML sequences under their keys."""

    def increase_indent(self, flow=False, indentless=False):
        """Use block indentation for sequences, matching the example configuration."""
        return super().increase_indent(flow, False)

    def represent_ordered_mapping(self, data: OrderedDict) -> yaml.MappingNode:
        """Serialize a configuration mapping in its existing insertion order."""
        return self.represent_dict(data.items())


_ConfigDumper.add_representer(OrderedDict, _ConfigDumper.represent_ordered_mapping)
_ConfigDumper.add_representer(SecretStr, represent_secret_yaml)


def _ordered_config(value: Any) -> Any:
    """Project config containers in declaration order while preserving scalar types."""
    if isinstance(value, dict):
        return OrderedDict((key, _ordered_config(item)) for key, item in value.items())
    if isinstance(value, list):
        return [_ordered_config(item) for item in value]
    if is_dataclass(value) and not isinstance(value, type):
        return OrderedDict((item.name, _ordered_config(getattr(value, item.name))) for item in fields(value))
    return value


class YAMLConfigMixin:
    """Reusable YAML serialization and dataclass initialization helpers."""

    @classmethod
    def _normalize_loaded_data(cls, data: dict[str, Any]) -> dict[str, Any]:
        """Allow a concrete configuration class to normalize legacy names before field conversion."""
        return data

    @classmethod
    def _initialize_from_dict(  # pylint: disable=too-many-return-statements,too-many-branches
        cls, t: Type, data: Any
    ) -> Any:
        """Try to initialize given type field-by-field recursively with data from dictionary."""
        origin = get_origin(t)

        if origin is Union or origin is UnionType:  # both actually required
            for inner_type in t.__args__:
                if inner_type is NoneType and data is None:
                    return None
                if inner_type is NoneType:
                    continue
                try:
                    return cls._initialize_from_dict(inner_type, data)
                except Exception:  # pylint: disable=broad-except
                    pass
            raise ValueError(f"Configuration value does not match type '{t}'")

        if origin is Literal:
            if data in t.__args__:
                return data
            raise ValueError(f"Configuration value does not match literal '{t}'")

        if origin is list:
            if not isinstance(data, list):
                raise TypeError("Expected a YAML sequence")
            item_type = t.__args__[0] if t.__args__ else Any
            return [cls._initialize_from_dict(item_type, item) for item in data]

        if origin is dict:
            return data

        if t is bool and not isinstance(data, bool):
            raise TypeError("Expected a YAML boolean")

        if not isinstance(data, dict):
            return t(data)

        init_dict = {}
        for fld in fields(t):
            if fld.name not in data or data.get(fld.name) is None:
                if fld.name in data and data.get(fld.name) is None:
                    field_origin = get_origin(fld.type)
                    if field_origin is Union or field_origin is UnionType:
                        if NoneType in fld.type.__args__:
                            init_dict[fld.name] = None
                            continue
                if fld.default is not MISSING:
                    init_dict[fld.name] = fld.default
                    continue
                if fld.default_factory is not MISSING:  # type: ignore[attr-defined]
                    init_dict[fld.name] = fld.default_factory()  # type: ignore[misc]
                    continue
                inner_data = {}
            else:
                inner_data = data[fld.name]
            init_dict[fld.name] = cls._initialize_from_dict(fld.type, inner_data)
        return t(**init_dict)

    db: MultipleDBsConfig
    observability: ObservabilityConfig

    def to_order_dict(self) -> OrderedDict:
        """Return a fresh ordered configuration tree for serialization."""
        return _ordered_config(self)

    def dump(self, file: str | Path | TextIO) -> None:
        """Write YAML to a path or stream using the example configuration layout."""
        if isinstance(file, (str, Path)):
            with open(str(file), "w", encoding="utf-8") as file_w:
                yaml.dump(self.to_order_dict(), file_w, Dumper=_ConfigDumper)
        else:
            yaml.dump(self.to_order_dict(), file, Dumper=_ConfigDumper)

    @classmethod
    def load(cls, file: str | Path | TextIO):
        """Import config from the given filename or raise `ValueError` on error."""

        try:
            if isinstance(file, (str, Path)):
                with open(file, "r", encoding="utf-8") as file_r:
                    data = yaml.safe_load(file_r)
            else:
                data: dict = yaml.safe_load(file)

            return cls._initialize_from_dict(cls, cls._normalize_loaded_data(data or {}))
        except TypeError as exc:
            raise ValueError(f"Seems like config file is invalid: {file}") from exc
        except Exception as exc:
            raise ValueError(f"Could not read app config file: {file}") from exc

    @classmethod
    def from_file(cls, config_path: str | Path):
        """Load configuration from the given path."""

        if not config_path or not Path(config_path).is_file():
            raise ValueError(f"Requested config is not a valid file: {config_path}")

        return cls.load(config_path)


@dataclass
class SWAPIConfig(YAMLConfigMixin):
    """Group the API, database, telemetry and storage configuration for one HTTP process."""

    api: APIConfig
    db: MultipleDBsConfig
    observability: ObservabilityConfig
    storage: MinioConfig = field(default_factory=MinioConfig)

    @property
    def app(self) -> APIConfig:
        """Backward-compatible alias for configs that used the old `app` naming."""
        return self.api

    @classmethod
    def _normalize_loaded_data(cls, data: dict[str, Any]) -> dict[str, Any]:
        """Accept the legacy app section when no explicit api section is supplied."""
        if "api" not in data and "app" in data:
            data = dict(data)
            data["api"] = data["app"]
        return data

    @classmethod
    def get_example(cls) -> "SWAPIConfig":
        """Generate an example of API configuration."""

        res = cls(
            api=APIConfig(
                uvicorn=UvicornConfig(host="0.0.0.0", port=8080, reload=True, forwarded_allow_ips=["127.0.0.1"]),
                debug=False,
                cors=CORSConfig(),
            ),
            db=MultipleDBsConfig(
                master=DBConfig(
                    host="localhost",
                    port=5432,
                    database="sw_db",
                    user="postgres",
                    password="postgres",
                    pool_size=15,
                ),
                replicas=[
                    DBConfig(
                        host="localhost",
                        port=5433,
                        user="readonly",
                        password="readonly",
                        database="sw_db",
                        pool_size=8,
                    )
                ],
            ),
            observability=ObservabilityConfig(
                logging=LoggingConfig(
                    stderr_level="INFO",
                    root_logger_level="INFO",
                    exporter=ExporterConfig(endpoint="http://127.0.0.1:4317", level="INFO", tls_insecure=True),
                    files=[FileLogger(filename="logs/info.log", level="INFO")],
                ),
                prometheus=PrometheusConfig(host="0.0.0.0", port=9090),
                jaeger=JaegerConfig(endpoint="http://127.0.0.1:4318/v1/traces"),
            ),
        )
        return res


@dataclass
class SWBotConfig(YAMLConfigMixin):
    """Group polling, database, telemetry and storage configuration for one Telegram process."""

    bot: BotConfig
    db: MultipleDBsConfig
    observability: ObservabilityConfig
    storage: MinioConfig = field(default_factory=MinioConfig)

    @classmethod
    def get_example(cls) -> "SWBotConfig":
        """Generate an example of bot configuration."""

        return cls(
            bot=BotConfig(
                token=SecretStr("!env(TELEGRAM_BOT_TOKEN)"),
                default_parse_mode="HTML",
                polling=BotPollingConfig(
                    timeout=30,
                    allowed_updates=None,
                    handle_signals=True,
                    drop_pending_updates=False,
                    tasks_concurrency_limit=None,
                ),
            ),
            db=MultipleDBsConfig(
                master=DBConfig(
                    host="localhost",
                    port=5432,
                    database="sw_db",
                    user="postgres",
                    password="postgres",
                    pool_size=15,
                ),
                replicas=None,
            ),
            observability=ObservabilityConfig(
                logging=LoggingConfig(
                    stderr_level="INFO",
                    root_logger_level="INFO",
                    exporter=ExporterConfig(endpoint="http://127.0.0.1:4317", level="INFO", tls_insecure=True),
                    files=[FileLogger(filename="logs/bot.log", level="INFO")],
                ),
                prometheus=PrometheusConfig(host="0.0.0.0", port=9091),
                jaeger=JaegerConfig(endpoint="http://127.0.0.1:4318/v1/traces"),
            ),
        )
