"""Strict parsing for the stable import callback format."""

from dataclasses import dataclass

from sw_bot.messages import text as copy_text

_ARGUMENT_COUNTS = {
    "istart": (0, 0),
    "iview": (1, 1),
    "ianswer": (3, 3),
    "idiscard": (2, 2),
    "icollect": (2, 2),
    "iparse": (2, 2),
    "ichoose": (3, 3),
    "ifields": (3, 3),
    "ifield": (3, 3),
    "isubmit": (2, 2),
    "iadd": (2, 3),
    "iremove": (2, 5),
    "imodtarget": (3, 3),
    "iext": (2, 4),
    "iextpage": (3, 3),
}


def callback_data(action: str, *parts: int) -> str:
    """Build existing callback tokens without putting draft contents in Telegram."""
    return "sw:" + ":".join((action, *(str(part) for part in parts)))


@dataclass(frozen=True)
class ImportCallback:
    """Validated numeric arguments; the first two identify the draft and revision."""

    action: str
    values: tuple[int, ...]

    @classmethod
    def parse(cls, action: str, parts: list[str]) -> "ImportCallback | None":
        """Ignore another dialog's actions and reject malformed import buttons."""
        if action not in _ARGUMENT_COUNTS:
            return None
        minimum, maximum = _ARGUMENT_COUNTS[action]
        if not minimum <= len(parts) <= maximum:
            raise ValueError(copy_text("callbacks.ImportCallback.parse.text_01"))
        values = tuple(_number(part) for part in parts)
        if any(value <= 0 for value in values[:2]):
            raise ValueError(copy_text("callbacks.ImportCallback.parse.text_01"))
        return cls(action, values)


def _number(value: str) -> int:
    """Parse a nonnegative callback segment into a numeric identifier."""
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal() or len(value) > 19:
        raise ValueError(copy_text("callbacks.ImportCallback.parse.text_01"))
    number = int(value)
    if number >= 2**63:
        raise ValueError(copy_text("callbacks.ImportCallback.parse.text_01"))
    return number
