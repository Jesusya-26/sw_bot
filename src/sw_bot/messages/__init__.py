"""Editable Russian interface copy shared by Telegram and application failures."""

from functools import lru_cache
from importlib.resources import files
from string import Formatter
from types import MappingProxyType
from typing import Mapping

import yaml

_SafeLoader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


class _UniqueKeys(_SafeLoader):  # pylint: disable=too-many-ancestors
    """Load copy with safe scalar types and reject duplicate keys within a file."""


def _mapping(loader, node):
    """Build a YAML mapping while rejecting keys repeated in the same file."""
    result = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node)
        if key in result:
            raise ValueError(f"Duplicate message key: {key}")
        result[key] = loader.construct_object(value_node)
    return result


_UniqueKeys.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping)


@lru_cache(maxsize=1)
def catalog() -> Mapping[str, str]:
    """Load packaged copy once; restart the application after editing YAML files."""
    result = {}
    for path in sorted(files(__package__).joinpath("ru").iterdir(), key=lambda item: item.name):
        if not path.name.endswith(".yaml"):
            continue
        entries = yaml.load(path.read_text(encoding="utf-8"), Loader=_UniqueKeys)
        if not isinstance(entries, dict):
            raise ValueError(f"Message catalog must be a mapping: {path.name}")
        for key, value in entries.items():
            if not isinstance(key, str) or not isinstance(value, str) or key in result:
                raise ValueError(f"Invalid or duplicate message entry: {key!r}")
            result[key] = value
    return MappingProxyType(result)


@lru_cache(maxsize=1024)
def _placeholders(key: str, template: str) -> frozenset[str]:
    """Validate named fields once per template, including nested format specifiers."""
    fields = set()
    pending = [template]
    formatter = Formatter()
    while pending:
        for _, field, spec, _ in formatter.parse(pending.pop()):
            if field is None:
                continue
            if not field.isidentifier():
                raise ValueError(f"Only named placeholders are supported: {key}")
            fields.add(field)
            if spec:
                pending.append(spec)
    return frozenset(fields)


def text(message_key: str, /, **values) -> str:
    """Return literal copy or format it with exactly the declared named arguments."""
    template = catalog()[message_key]
    if not values:
        return template
    fields = _placeholders(message_key, template)
    if fields != values.keys():
        raise KeyError(f"Message arguments do not match {message_key}: {sorted(fields)}")
    return template.format_map(values)
