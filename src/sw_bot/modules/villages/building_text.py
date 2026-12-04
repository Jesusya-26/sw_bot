"""Separate explicitly marked building mechanics from retained world descriptions."""

import re

_HEADING = re.compile(r"^(?:эффект(?:ы)?|бонус(?:ы)?)(?:\s*[:—–-]\s*|\s*$)", re.IGNORECASE)
_NPC = re.compile(r"\[NPC\]", re.IGNORECASE)
# These reviewed paragraphs introduce mechanics in the original Konoha export.
_REVIEWED_STARTS = {
    "konoha:building:10": "На каждый ранг вступившего",
    "konoha:building:17": "⏫ ПОВЫШЕНИЕ РЕПУТАЦИИ",
    "konoha:building:94": "САБОТАЖ И ЛИКВИДАЦИЯ",
    "konoha:building:92": "Плата:",
    "konoha:building:114": "Добро пожаловать в аптеку!",
    "konoha:building:115": "Как и аптека, лавка должна пополняться.",
}
_REVIEWED_LORE_STARTS = {
    "konoha:building:21": "Хозяйка мастерской:",
    "konoha:building:42": "За жизнью этого зеленого царства",
}


def split_building_text(text: str | None, *, import_key: str | None = None) -> tuple[str | None, str | None]:
    """Keep unclassified prose as lore; never infer numeric effects from narrative text."""
    if not text:
        return text, None
    lore, effects = [], []
    in_effect = False
    for paragraph in text.split("\n\n"):
        stripped = re.sub(r"^[^А-Яа-яA-Za-z]+", "", paragraph.strip())
        heading = _HEADING.match(stripped)
        reviewed = _REVIEWED_STARTS.get(import_key or "")
        lore_start = _REVIEWED_LORE_STARTS.get(import_key or "")
        if _NPC.search(paragraph[:100]) or (lore_start and paragraph.startswith(lore_start)):
            in_effect = False
        elif heading or stripped.startswith("Механика исследования:") or (reviewed and paragraph.startswith(reviewed)):
            in_effect = True
            if heading:
                paragraph = stripped[heading.end() :]
        if paragraph.strip():
            (effects if in_effect else lore).append(paragraph)
    return "\n\n".join(lore) or None, "\n\n".join(effects) or None
