"""Exact primitive validation shared by JSON effect contracts."""

from decimal import Decimal, InvalidOperation
from typing import Any

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.messages import text as copy_text


def positive_id(value: Any) -> int:
    """Accept an integer identifier without coercing booleans or strings."""
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ApplicationValidationError(copy_text("economy.effect_handlers.validation.positive_id.text_01"))
    return value


def decimal_value(value: Any, *, nonzero: bool = False) -> str:
    """Preserve exact decimal values supported by the effect columns."""
    try:
        if isinstance(value, bool):
            raise ValueError("boolean")
        result = Decimal(str(value))
        if not result.is_finite() or abs(result) >= Decimal("1000000000") or result.as_tuple().exponent < -3:
            raise ValueError("out of range")
        if nonzero and result == 0:
            raise ValueError("zero")
        return str(result)
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ApplicationValidationError(copy_text("economy.effect_handlers.validation.decimal_value.text_01")) from exc


def require_action(effect: dict[str, Any], actions: set[str], message: str) -> None:
    """Reject operations outside this effect kind's supported lifecycle."""
    if effect.get("action") not in actions:
        raise ApplicationValidationError(message)
