"""Small mission views and explicit input contracts."""

from dataclasses import dataclass
from typing import Any

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.messages import text as copy_text

STATUSES = {
    "planned": copy_text("style.text_08"),
    "in_progress": copy_text("contracts.STATUSES.text_02"),
    "completed": copy_text("contracts.STATUSES.text_03"),
    "failed": copy_text("contracts.STATUSES.text_04"),
    "cancelled": copy_text("presentation.text_13"),
}
RESULTS = {
    "success": copy_text("display_values.text_54"),
    "failure": copy_text("contracts.RESULTS.text_02"),
    "mixed": copy_text("contracts.RESULTS.text_03"),
    "unknown": copy_text("contracts.RESULTS.text_04"),
}
KINDS = {"ordinary": copy_text("contracts.KINDS.text_01"), "event": copy_text("contracts.KINDS.text_02")}


@dataclass(frozen=True)
class MissionDTO:
    """Represent a visible mission and the actions available to the current actor."""

    mission_id: int
    data: dict[str, Any]
    participants: tuple[dict[str, Any], ...]
    can_manage: bool
    my_character_id: int | None


def text(value, label: str, *, limit: int = 16000, optional: bool = False) -> str:
    """Keep bounded literal prose without interpreting user markup."""
    if not isinstance(value, str) or len(value.strip()) > limit or (not value.strip() and not optional):
        raise ApplicationValidationError(copy_text("missions.contracts.text.text_01", label=label, limit=limit))
    return value.strip()


def capacity(value) -> int:
    """Require an integer participant limit from one to one thousand."""
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 1000:
        raise ApplicationValidationError(copy_text("missions.contracts.capacity.text_01"))
    return value


def result(value: str, *, individual: bool = False) -> str:
    """Validate the mission outcome, allowing mixed results only for the mission as a whole."""
    if value not in ({"success", "failure"} if individual else {"success", "failure", "mixed"}):
        raise ApplicationValidationError(copy_text("missions.contracts.result.text_01"))
    return value


def reward(value) -> int:
    """Validate a nonnegative whole-ryo reward within the storage bounds."""
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value < 2**62:
        raise ApplicationValidationError(copy_text("missions.contracts.reward.text_01"))
    return value
