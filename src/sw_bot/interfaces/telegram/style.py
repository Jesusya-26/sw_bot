"""Compose restrained cards and safe Telegram entities from literal text."""

import re
import unicodedata
from collections.abc import Sequence

from aiogram.types import MessageEntity
from aiogram.utils.formatting import Bold, Text

from sw_bot.messages import text as copy_text
from sw_bot.modules.dossiers.editing import LABELS, STAT_LABELS

_LABEL = re.compile(r"^(\s*[^:\n]{1,64}:)(?=\s|$)(.*)$")
_BULLET = re.compile(r"^(\s*(?:•|↳)\s+)(.+)$")
_FIELD_LABELS = (
    frozenset(LABELS.values())
    | frozenset(STAT_LABELS.values())
    | {
        copy_text("dossier_view._overview.text_01"),
        copy_text("style.text_02"),
        copy_text("presentation._development.text_02"),
        copy_text("display_values.text_19"),
        copy_text("presentation.text_08"),
        copy_text("style.text_06"),
        copy_text("style.text_07"),
        copy_text("style.text_08"),
        copy_text("style.text_09"),
        copy_text("style.text_10"),
        copy_text("style.text_11"),
        copy_text("style.text_12"),
        copy_text("style.text_13"),
        copy_text("display_values.text_22"),
        copy_text("style.text_15"),
        copy_text("style.text_16"),
        copy_text("dossier_view._inventory.text_01"),
        copy_text("style.text_18"),
        copy_text("dossier_view._inventory.text_02"),
        copy_text("dossier_view._inventory.text_03"),
        copy_text("dossier_view._inventory.text_04"),
        copy_text("presentation.text_05"),
        copy_text("style.text_23"),
        copy_text("review_editor.editor_entries.text_04"),
        copy_text("style.text_25"),
        copy_text("dossier_view._stats.text_01"),
        copy_text("dossier_view._stats.text_02"),
        copy_text("dossier_view._stats.text_04"),
        copy_text("inventory_display._technique_attribution.text_03"),
        copy_text("style.text_30"),
        copy_text("style.text_31"),
        copy_text("style.text_32"),
        copy_text("display_values.text_78"),
        copy_text("display_names.text_02"),
        copy_text("display_names.text_03"),
        copy_text("style.text_36"),
        copy_text("style.text_37"),
        copy_text("presentation.text_84"),
        copy_text("style.text_39"),
        copy_text("style.text_40"),
        copy_text("style.text_41"),
        copy_text("dossier_view._techniques.text_02"),
        copy_text("style.text_43"),
        copy_text("style.text_44"),
        copy_text("style.text_45"),
    }
)


def _line_nodes(line: str) -> tuple:
    """Emphasize a title or a field name, never the amount or a prose sentence."""
    bullet = _BULLET.match(line)
    prefix, content = bullet.groups() if bullet else ("", line)
    label = _LABEL.match(content)
    if label:
        name = label.group(1).strip().rstrip(":")
        if (
            name in _FIELD_LABELS
            or name.startswith(copy_text("inventory_display.inventory_carried_heading.text_01"))
            and name.endswith(")")
        ):
            return prefix, Bold(label.group(1)), label.group(2)
    if bullet:
        for separator in (" ×", " — "):
            if separator in content:
                name, rest = content.split(separator, 1)
                return prefix, Bold(name), separator + rest
        # Renderers put standalone feature and technique titles on their own line.
        if not any(character in content for character in ".!?;:"):
            return prefix, Bold(content)
    if line.strip().startswith(
        (copy_text("style._line_nodes.text_02"), copy_text("style._line_nodes.text_03"))
    ) and line.endswith(":"):
        return (Bold(line),)
    return (line,)


def _card_heading(title: str, icon: str) -> str:
    """Use one leading icon even when a caller passes an already composed heading."""
    if not title:
        return ""
    if unicodedata.category(title[0]) == "So":
        return title
    return f"{icon or copy_text('icons.default')} {title}"


def combine_headings(context: str, title: str) -> str:
    """Keep one icon and one heading when a card gains surrounding navigation context."""

    def plain(value):
        """Compare titles without a leading navigation icon."""
        return value.partition(" ")[2] if value and unicodedata.category(value[0]) == "So" else value

    if not context or plain(context) == plain(title):
        return title
    return f"{title} · {plain(context)}"


def card(title: str, body: str = "", *, icon: str = "") -> str:
    """Separate a short heading from its body without adding markup to user data."""
    heading = _card_heading(title, icon)
    if not heading:
        return body
    if isinstance(body, BlockText):
        return BlockText(combine_headings(heading, body.heading) if body.heading else heading, body.blocks)
    return join_text((heading, body), separator="\n\n") if body else heading


class StyledText(str):
    """Carry trusted source emphasis and quote ranges in Python character offsets."""

    def __new__(
        cls,
        value: str,
        bold_spans: Sequence[tuple[int, int]] | None = None,
        *,
        literal_spans: Sequence[tuple[int, int]] | None = None,
        blockquote_spans: Sequence[tuple[int, int]] | None = None,
        spoiler_spans: Sequence[tuple[int, int]] | None = None,
    ):
        """Validate trusted span boundaries before attaching them to the string."""
        instance = super().__new__(cls, value)
        for name, supplied in (
            ("bold_spans", bold_spans),
            ("literal_spans", literal_spans),
            ("blockquote_spans", blockquote_spans),
            ("spoiler_spans", spoiler_spans),
        ):
            spans = tuple(getattr(value, name, ()) if supplied is None else supplied)
            if any(not 0 <= start < end <= len(value) for start, end in spans):
                raise ValueError("Source spans must be nonempty ranges inside the literal text")
            setattr(instance, name, spans)
        return instance

    def __getitem__(self, key):
        """Clip and rebase formatting spans when returning a contiguous slice."""
        value = super().__getitem__(key)
        if not isinstance(key, slice) or key.step not in (None, 1):
            return value
        start, end, _ = key.indices(len(self))
        if end <= start:
            return StyledText(value)
        spans = {
            name: [
                (max(left, start) - start, min(right, end) - start)
                for left, right in getattr(self, name)
                if left < end and right > start
            ]
            for name in ("bold_spans", "literal_spans", "blockquote_spans", "spoiler_spans")
        }
        return StyledText(value, **spans)

    def __add__(self, other):
        """Concatenate text while preserving both operands' source spans."""
        return join_text((self, other), separator="") if isinstance(other, str) else NotImplemented

    def __radd__(self, other):
        """Prepend text and keep the source spans attached to the correct offsets."""
        return join_text((other, self), separator="") if isinstance(other, str) else NotImplemented


def join_text(parts: Sequence[str], *, separator: str = "\n") -> str:
    """Join literal text while carrying only explicitly supplied source ranges."""
    spans = {name: [] for name in ("bold_spans", "literal_spans", "blockquote_spans", "spoiler_spans")}
    offset = 0
    for index, part in enumerate(parts):
        if index:
            offset += len(separator)
        for name, ranges in spans.items():
            ranges.extend((start + offset, end + offset) for start, end in getattr(part, name, ()))
        offset += len(part)
    value = separator.join(str(part) for part in parts)
    return StyledText(value, **spans) if any(spans.values()) else value


class BlockText(StyledText):
    """Carry indivisible card boundaries without changing the literal string API."""

    def __new__(cls, heading: str, blocks: Sequence[str]):  # pylint: disable=signature-differs
        """Render the literal card and retain its original pagination units."""
        body = join_text(blocks, separator="\n\n")
        value = card(heading, body) if heading else body
        instance = super().__new__(cls, value)
        instance.heading = heading
        instance.blocks = tuple(blocks)
        return instance


def card_blocks(title: str, blocks: Sequence[str], *, icon: str = "") -> str:
    """Render a section while retaining its card boundaries for all delivery paths."""
    return BlockText(_card_heading(title, icon), blocks)


def utf16_length(text: str) -> int:
    """Measure the text length used by Telegram message and entity limits."""
    return len(text.encode("utf-16-le")) // 2


def split_blocks(blocks: Sequence[str], *, heading: str = "", limit: int = 4096) -> tuple[str, ...]:
    """Pack complete cards, expanding to Telegram's limit before splitting one card."""
    chunks = []
    current = heading + "\n\n" if heading else ""
    for index, block in enumerate(blocks):
        separator = "\n\n" if index else ""
        combined_size = utf16_length(current + separator + block)
        if combined_size <= limit or (current in ("", heading + "\n\n") and combined_size <= 4096):
            current += separator + block
            continue
        if separator and utf16_length(current + separator) <= 4096:
            current += separator
            separator = ""
        if current:
            chunks.append(current)
            current = ""
        if utf16_length(separator + block) <= 4096:
            current = separator + block
            continue
        if separator and utf16_length(block) <= 4096:
            # The separator belongs to the layout, never to an empty Telegram message.
            current = block
            continue
        remainder = separator + block
        continuation = 1
        while remainder:
            marker = copy_text("style.split_blocks.text_01", continuation=continuation) if continuation > 1 else ""
            available = min(4096, max(limit, 64)) - utf16_length(marker)
            part = _split_plain_text(remainder, available)[0]
            chunks.append(marker + part)
            remainder = remainder[len(part) :]
            continuation += 1
    if current:
        chunks.append(current)
    return tuple(chunks)


def split_text(text: str, limit: int = 3500) -> tuple[str, ...]:
    """Bound plain text by the target; complete cards may use Telegram's full limit."""
    if not isinstance(text, str) or not isinstance(limit, int) or isinstance(limit, bool) or limit < 2 or limit > 4096:
        raise ValueError("Message limit must be an integer between 2 and 4096")
    if isinstance(text, BlockText):
        return split_blocks(text.blocks, heading=text.heading, limit=limit)
    return _split_plain_text(text, limit)


def _split_plain_text(text: str, limit: int) -> tuple[str, ...]:
    """Split unstructured text losslessly at a nearby newline when possible."""
    chunks = []
    while text:
        used, boundary = 0, 0
        for index, char in enumerate(text):
            units = 2 if ord(char) > 0xFFFF else 1
            if used + units > limit:
                break
            used += units
            boundary = index + 1
        if boundary < len(text):
            newline = text.rfind("\n", 0, boundary)
            if newline >= boundary // 2:
                boundary = newline + 1
        chunks.append(text[:boundary])
        text = text[boundary:]
    return tuple(chunks)


def format_text(text: str, *, title: bool = True) -> Text:
    """Build native Telegram entities while preserving literal characters."""
    nodes = []
    for index, line in enumerate(text.split("\n")):
        if index:
            nodes.append("\n")
        if title and index == 0 and len(line) <= 160:
            nodes.append(Bold(line) if line else line)
        else:
            nodes.extend(_line_nodes(line))
    return Text(*nodes)


def formatted_parts(text: str, *, limit: int = 3500) -> tuple[dict, ...]:
    """Format each bounded part independently so entity offsets never cross messages."""
    span_attrs = ("bold_spans", "literal_spans", "blockquote_spans", "spoiler_spans")
    parts = []
    for index, chunk in enumerate(split_text(text, limit)):
        part = format_text(chunk, title=index == 0).as_kwargs()
        if any(getattr(chunk, name, ()) for name in span_attrs):
            _source_entities(chunk, part)
        parts.append(part)
    return tuple(parts)


def _source_entities(text: StyledText, part: dict) -> None:
    """Merge trusted source emphasis with automatic labels in Telegram UTF-16 units."""
    entities = part.get("entities") or []
    literal = [(utf16_length(text[:start]), utf16_length(text[:end])) for start, end in text.literal_spans]
    spoilers = [(utf16_length(text[:start]), utf16_length(text[:end])) for start, end in text.spoiler_spans]
    ranges = [
        (entity.offset, entity.offset + entity.length)
        for entity in entities
        if entity.type == "bold"
        and not any(entity.offset < end and entity.offset + entity.length > start for start, end in literal)
    ]
    ranges.extend((utf16_length(text[:start]), utf16_length(text[:end])) for start, end in text.bold_spans)
    merged = []
    for start, end in sorted(ranges):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    styled = (
        [entity for entity in entities if entity.type != "bold"]
        + [MessageEntity(type="bold", offset=start, length=end - start) for start, end in merged]
        + [
            MessageEntity(type="blockquote", offset=utf16_length(text[:start]), length=utf16_length(text[start:end]))
            for start, end in text.blockquote_spans
        ]
    )
    part["entities"] = sorted(
        [
            entity
            for entity in styled
            if not any(entity.offset < end and start < entity.offset + entity.length for start, end in spoilers)
        ]
        + [MessageEntity(type="spoiler", offset=start, length=end - start) for start, end in spoilers],
        key=lambda entity: (entity.offset, -entity.length),
    )
