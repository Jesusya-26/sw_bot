"""Separate an author's source signature from a reviewed character link."""

import re
from collections.abc import Mapping

_NIN_VALUE = r"(?:нин|nin)\s*=\s*[+-]?\d+(?:[.,]\d+)?"
_STAT_ANNOTATION = re.compile(rf"\s*(?:\(\s*{_NIN_VALUE}\s*\)|\[\s*{_NIN_VALUE}\s*\])\s*$", re.IGNORECASE)


def author_name(reference: str | None) -> str:
    """Remove only an explicit trailing Nin annotation when comparing names."""
    return _STAT_ANNOTATION.sub("", reference or "").strip()


def is_self_author(reference: str | None, self_name: str | None, resolution: Mapping | None = None) -> bool:
    """Use an explicit owner choice or an exact name, retaining chosen external links."""
    choice = resolution or {}
    if choice.get("existing_id") is not None or choice.get("unlinked") is True or choice.get("create_new") is True:
        return False
    if choice.get("self") is True:
        return bool(self_name)
    name = author_name(reference)
    return bool(name and self_name and name.casefold() == author_name(self_name).casefold())
