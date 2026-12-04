"""Database configuration class is defined here."""

import os
from dataclasses import dataclass
from typing import Any

from sw_bot.shared.secrets import SecretStr


def _resolve_name(value: str) -> str:
    """Resolve an explicit environment reference used for a database or role name."""
    if not value.startswith("!env(") or not value.endswith(")"):
        return value
    variable = value[5:-1]
    result = os.environ.get(variable)
    if not result:
        raise ValueError(f"Database configuration requires a nonempty {variable} environment variable")
    return result


@dataclass
class DBConfig:
    """Describe one PostgreSQL endpoint and the maximum number of connections the process may open to it."""

    host: str
    port: int
    database: str
    user: str
    password: SecretStr
    pool_size: int

    def __post_init__(self):
        """Resolve deployment names and keep the password redacted in diagnostics."""
        self.database = _resolve_name(self.database)
        self.user = _resolve_name(self.user)
        self.password = SecretStr(self.password)


@dataclass
class MultipleDBsConfig:
    """Identify the writable database and optional read replicas for one process."""

    master: DBConfig
    replicas: list[DBConfig] | None = None

    def __post_init__(self):
        """Normalize nested YAML mappings into endpoint configuration objects."""
        _dict_to_dataclass(self, "master", DBConfig)
        if self.replicas is not None:
            _list_dict_to_dataclasses(self, "replicas", DBConfig)


def _list_dict_to_dataclasses(config_entry: Any, field_name: str, need_type: type) -> None:
    """Convert mapping entries in an existing replica list while retaining typed entries."""
    list_dict = getattr(config_entry, field_name)
    for i in range(len(list_dict)):  # pylint: disable=consider-using-enumerate
        if isinstance(list_dict[i], dict):
            list_dict[i] = need_type(**list_dict[i])


def _dict_to_dataclass(config_entry: Any, field_name: str, need_type: type) -> None:
    """Convert a nested mapping in place if the configuration field is not already typed."""
    value = getattr(config_entry, field_name)
    if isinstance(value, dict):
        setattr(config_entry, field_name, need_type(**value))
