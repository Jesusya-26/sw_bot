"""Normalize imported title casing without rewriting stored player text."""

import re

from sw_bot.messages import text as copy_text

_WORD = re.compile(r"[A-Za-zА-Яа-яЁё]+")
_ABBREVIATIONS = frozenset(
    {
        copy_text("display_names.text_01"),
        copy_text("display_names.text_02"),
        copy_text("display_names.text_03"),
        copy_text("display_names.text_04"),
        copy_text("display_names.text_05"),
        copy_text("display_names.text_06"),
        copy_text("display_names.text_07"),
        "HTML",
        "PDF",
        "DOCX",
        "TXT",
        "API",
        "MCP",
    }
)


def normalize_name(value: str) -> str:
    """Reduce accidental capitals in names while retaining ranks and common acronyms."""

    def normalize(match: re.Match) -> str:
        """Normalize one regex-delimited token while retaining known abbreviations."""
        word = match.group()
        return word.capitalize() if word.isupper() and len(word) > 2 and word not in _ABBREVIATIONS else word

    return _WORD.sub(normalize, value)
