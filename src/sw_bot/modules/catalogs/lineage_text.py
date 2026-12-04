"""Normalize readable lineage rules while keeping their source evidence separate."""

import re
from collections.abc import Iterable


def normalize_lineage_text(text: str) -> str:
    """Keep paragraph and list boundaries without source typography whitespace."""
    lines = [re.sub(r"[^\S\n]+", " ", line).strip() for line in text.replace("\r\n", "\n").split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def join_lineage_rules(chunks: Iterable[str]) -> str:
    """Include shared conditions once, including conditions quoted in a longer rule."""
    paragraphs = [
        paragraph for chunk in chunks for paragraph in normalize_lineage_text(chunk).split("\n\n") if paragraph
    ]
    keys = [" ".join(paragraph.split()).casefold() for paragraph in paragraphs]
    result = []
    seen = set()
    for paragraph, key in zip(paragraphs, keys):
        if key in seen or len(key) >= 20 and any(key != other and key in other for other in keys):
            continue
        seen.add(key)
        result.append(paragraph)
    return "\n\n".join(result)
