"""Preserve Telegram entity offsets in previews, saved posts and notifications."""

from aiogram.types import MessageEntity


def units(text):
    """Count UTF-16 code units as required by Telegram."""
    return len(text.encode("utf-16-le")) // 2


def clipped(entities, start, end):
    """Intersect spans with a message part and rebase its offsets."""
    result = []
    for entity in entities:
        left = max(start, entity["offset"])
        right = min(end, entity["offset"] + entity["length"])
        if right > left:
            result.append({**entity, "offset": left - start, "length": right - left})
    return result


def parts(entry):
    """Keep normal posts intact and split longer Mini App posts without truncation."""
    text = entry["title"] + "\n" + entry["body"]
    offset = 0
    while text:
        stop = min(4096, len(text))
        if stop < len(text):
            split = text.rfind("\n", 2048, stop)
            if split >= 0:
                stop = split + 1
        part, text = text[:stop], text[stop:]
        end = offset + units(part)
        spans = clipped(entry.get("entities") or [], offset, end)
        yield part, [MessageEntity.model_validate(entity) for entity in spans]
        offset = end
