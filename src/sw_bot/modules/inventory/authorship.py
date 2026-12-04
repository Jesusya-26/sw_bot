"""Capture historical Ninjutsu at creation, independently of character links."""

import re
from decimal import Decimal, InvalidOperation

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.database import models as m
from sw_bot.messages import text as copy_text

_ANNOTATION = re.compile(r"(?:\(\s*|\[\s*)(?:нин|nin)\s*=\s*([+]?\d+(?:[.,]\d+)?)\s*[)\]]\s*$", re.IGNORECASE)


def _number(value) -> Decimal:
    """Validate historical Ninjutsu against the precision and bounds of the stored column."""
    try:
        number = Decimal(str(value).replace(",", "."))
        if not number.is_finite() or number < 0 or number >= 10_000_000 or number != number.quantize(Decimal(".001")):
            raise ValueError("Ninjutsu must be a nonnegative Numeric(10,3) value")
    except InvalidOperation as exc:
        raise ValueError("Invalid Ninjutsu value") from exc
    return number


def parse_ninjutsu(label: str | None) -> Decimal | None:
    """Extract a valid explicit trailing Nin annotation without resolving a name."""
    match = _ANNOTATION.search(label or "")
    if match is None:
        return None
    try:
        return _number(match.group(1))
    except ValueError:
        return None


async def snapshot_authorship(
    connection, *, character_id=None, label=None, ninjutsu=None
) -> tuple[int | None, Decimal | None]:
    """Prefer caller evidence, then a signature, then a known author's current stat."""
    value = _number(ninjutsu) if ninjutsu is not None else parse_ninjutsu(label)
    if value is None and character_id is not None:
        stat = m.CharacterStat
        value = (
            await connection.execute(
                sa.select(stat.base_value + stat.bonus_value + stat.temporary_value)
                .join(m.StatType, m.StatType.stat_type_id == stat.stat_type_id)
                .where(stat.character_id == character_id, m.StatType.code == "ninjutsu")
            )
        ).scalar_one_or_none()
        value = _number(value) if value is not None else None
        if value is None:
            raise ApplicationValidationError(copy_text("inventory.authorship.snapshot_authorship.text_01"))
    return character_id, value
