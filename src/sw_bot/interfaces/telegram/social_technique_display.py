"""Present complete social rules with the source heading shown once."""

import hashlib
import re
from collections.abc import Mapping

from sw_bot.interfaces.telegram.style import StyledText, join_text
from sw_bot.modules.catalogs.import_contract import name_key
from sw_bot.modules.catalogs.social_source_styles import SOCIAL_SOURCE_STYLES
from sw_bot.shared.text import uppercase_initial

_SOURCE_HEADING = re.compile(r"^(.+?)\s+[—–-]\s+(\([^\n]+\))\s*$")


def render_social_technique(entry: Mapping, *, title: str) -> str:
    """Keep source mechanics, paragraphs and examples without inventing combat fields."""
    catalog = entry.get("catalog_entry") or {}
    description = catalog.get("description")
    if description is None:
        description = entry.get("description")
    if not description:
        return title
    description = uppercase_initial(str(description))
    first, separator, body = description.partition("\n")
    heading = _SOURCE_HEADING.fullmatch(first.strip().lstrip("• "))
    names = {name_key(str(name)) for name in (entry.get("name"), catalog.get("name")) if name}
    styled = _verified_source_style(description, names)
    if heading and name_key(heading[1]) in names:
        rendered_heading = f"{title} — {heading[2]}"
        if styled is not None:
            start = len(title) - len(title.lstrip("• "))
            rendered_heading = StyledText(
                rendered_heading,
                bold_spans=[(start, len(rendered_heading))],
                literal_spans=[(0, len(rendered_heading))],
            )
            return join_text((rendered_heading, styled[len(first) + 1 :])) if separator else rendered_heading
        return rendered_heading + (f"\n{body}" if separator else "")
    if name_key(first.strip().lstrip("• ")) in names:
        return title + (f"\n{body}" if separator else "")
    return f"{title}\n{description}"


def _verified_source_style(description: str, names: set[str]) -> StyledText | None:
    """Accept source ranges only for an exact current rule body and known identity."""
    checksum = hashlib.sha256(description.encode("utf-8")).hexdigest()
    for name in names:
        source = SOCIAL_SOURCE_STYLES["entries"].get(name)
        if source and source["description_sha256"] == checksum:
            return StyledText(
                description,
                bold_spans=source["bold_spans"],
                literal_spans=[(0, len(description))],
                blockquote_spans=source["blockquote_spans"],
            )
    return None
