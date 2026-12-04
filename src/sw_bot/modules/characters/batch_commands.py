"""Parse bounded, explicit dossier commands without guessing missing game data."""

import re
from dataclasses import dataclass

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.messages import text as copy_text
from sw_bot.modules.economy.effect_handlers.validation import decimal_value

CATEGORIES = frozenset({"inventory", "combat", "social", "stat", "mixed"})
MAX_LINES = 30
MAX_TEXT = 12000
_NUMBER = r"[+-]?\d+(?:[.,]\d{1,3})?"
_LOCATIONS = {"с собой": "carried", "надето": "equipped", "хранилище": "storage", "в хранилище": "storage"}
_COMPONENTS = {"база": "base", "бонус": "bonus", "временно": "temporary"}
_RANKS = str.maketrans({"Е": "E", "Д": "D", "С": "C", "В": "B", "А": "A"})
_SECTIONS = {
    "снаряжение": "inventory",
    "боевые техники": "combat",
    "социальные техники": "social",
    "статы": "stat",
}


@dataclass(frozen=True)
class BatchCommand:
    """Retain source coordinates alongside the exact operation to resolve."""

    line_number: int
    line: str
    action: str
    name: str
    value: str | None = None
    option: str | None = None
    destination: str | None = None
    rank: str | None = None


def _content(line):
    """Remove optional source numbering and surrounding whitespace from one command."""
    return re.sub(r"^\s*\d+[.)]\s+", "", line).strip()


def is_section_header(line: str) -> bool:
    """Recognize header syntax before counting actual commands."""
    return _content(line).endswith(":")


def section_category(line: str) -> str:
    """Require an explicit known section rather than silently guessing a heading."""
    label = " ".join(_content(line)[:-1].casefold().split())
    category = _SECTIONS.get(label)
    if category is None:
        raise ApplicationValidationError(copy_text("characters.batch_commands.section_category.text_01"))
    return category


def infer_category(line: str) -> str:
    """Infer only syntax that uniquely identifies an unheaded command's domain."""
    head, option = _parts(_content(line))
    parts = head.split(maxsplit=1)
    action = parts[0].casefold()
    if action in {"перенести", "количество", "списать"}:
        return "inventory"
    if action in {"изучать", "прогресс"}:
        return "combat"
    if action in {"добавить", "удалить"}:
        name = parts[1] if len(parts) == 2 else ""
        if re.fullmatch(rf".+?\s+{_NUMBER}", name) or option is not None and option.casefold() in _LOCATIONS:
            return "inventory"
        if re.fullmatch(r".+?\s*\[[^\[\]]+\]", name):
            return "combat"
        raise ApplicationValidationError(copy_text("characters.batch_commands.infer_category.text_01"))
    if re.fullmatch(r".+?\s+[+-]\d+(?:[.,]\d{1,3})?", head):
        return "stat"
    raise ApplicationValidationError(copy_text("characters.batch_commands.infer_category.text_02"))


def _parts(line):
    """Split explicit command fields while preserving spaces within names."""
    parts = [part.strip() for part in line.replace("−", "-").split("|")]
    if len(parts) > 2 or any(not part for part in parts):
        raise ApplicationValidationError(copy_text("characters.batch_commands._parts.text_01"))
    return parts[0], parts[1] if len(parts) == 2 else None


def _quantity(text):
    """Parse a finite positive quantity using the accepted decimal separators."""
    if len(text) > 32 or re.fullmatch(_NUMBER, text) is None:
        raise ApplicationValidationError(copy_text("characters.batch_commands._quantity.text_01"))
    value = decimal_value(text.replace(",", "."), nonzero=True)
    if value.startswith("-"):
        raise ApplicationValidationError(copy_text("characters.batch_commands._quantity.text_02"))
    return value


def _named_quantity(text):
    """Separate a trailing quantity from the item name."""
    match = re.fullmatch(r"(.+?)\s+(\S+)", text)
    if match is None:
        raise ApplicationValidationError(copy_text("characters.batch_commands._named_quantity.text_01"))
    return match[1].strip(), _quantity(match[2])


def _location(text):
    """Normalize a user-facing location into an inventory storage key."""
    location = _LOCATIONS.get(" ".join(text.casefold().split()))
    if location is None:
        raise ApplicationValidationError(copy_text("characters.batch_commands._location.text_01"))
    return location


def parse_command(category: str, line_number: int, line: str) -> BatchCommand:
    """Require the selected category's grammar while preserving the original line."""
    content = _content(line)
    head, option = _parts(content)
    if category == "stat":
        match = re.fullmatch(r"(.+?)\s+([+-]\d+(?:[.,]\d{1,3})?)", head)
        if match is None:
            raise ApplicationValidationError(copy_text("characters.batch_commands.parse_command.text_01"))
        component = _COMPONENTS.get((option or "база").casefold())
        if component is None:
            raise ApplicationValidationError(copy_text("characters.batch_commands.parse_command.text_02"))
        value = decimal_value(match[2].replace(",", "."), nonzero=True)
        return BatchCommand(line_number, line, "stat", match[1].strip(), value, component)
    parts = head.split(maxsplit=1)
    if len(parts) != 2:
        raise ApplicationValidationError(copy_text("characters.batch_commands.parse_command.text_03"))
    action, name = parts[0].casefold(), parts[1].strip()
    if category == "inventory":
        if action == "перенести":
            places = re.split(r"\s*(?:->|→)\s*", option or "")
            if len(places) != 2:
                raise ApplicationValidationError(copy_text("characters.batch_commands.parse_command.text_04"))
            return BatchCommand(
                line_number, line, "move", name, option=_location(places[0]), destination=_location(places[1])
            )
        operations = {"добавить": "add", "удалить": "remove", "списать": "remove", "количество": "quantity"}
        if action not in operations:
            raise ApplicationValidationError(copy_text("characters.batch_commands.parse_command.text_05"))
        name, value = _named_quantity(name)
        location = _location(option) if option is not None else None
        return BatchCommand(line_number, line, operations[action], name, value, location)
    if option is not None:
        raise ApplicationValidationError(copy_text("characters.batch_commands.parse_command.text_06"))
    operations = {"добавить": "grant", "удалить": "remove", "изучать": "learning", "прогресс": "progress"}
    if action not in operations or category == "social" and action not in {"добавить", "удалить"}:
        raise ApplicationValidationError(
            copy_text("characters.batch_commands.parse_command.text_07")
            if category == "social"
            else copy_text("characters.batch_commands.parse_command.text_08")
        )
    value = None
    if action == "прогресс":
        name, value = _named_quantity(name)
        if not value.isascii() or not value.isdecimal() or int(value) > 2**31 - 1:
            raise ApplicationValidationError(copy_text("characters.batch_commands.parse_command.text_09"))
    rank_match = re.fullmatch(r"(.*?)\s*\[([^\[\]]+)\]", name)
    rank = None
    if rank_match:
        name, rank = rank_match[1].strip(), rank_match[2].strip().upper().translate(_RANKS)
        if category == "social" or rank not in {"E", "D", "C", "B", "A", "S"}:
            raise ApplicationValidationError(copy_text("characters.batch_commands.parse_command.text_10"))
    if not name:
        raise ApplicationValidationError(copy_text("characters.batch_commands.parse_command.text_11"))
    return BatchCommand(line_number, line, operations[action], name, value, rank=rank)
