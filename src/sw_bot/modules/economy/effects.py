"""Normalize JSON effects through their explicit, per-kind strategies."""

from collections.abc import Hashable
from typing import Any

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.messages import text as copy_text
from sw_bot.modules.economy.effect_handlers.contracts import Effect
from sw_bot.modules.economy.effect_handlers.registry import EFFECT_HANDLERS
from sw_bot.modules.economy.effect_handlers.validation import decimal_value, positive_id

__all__ = ["normalize_effects", "positive_id", "decimal_value"]


def normalize_effects(effects: list[dict[str, Any]] | tuple[dict[str, Any], ...]) -> list[Effect]:
    """Copy validated inputs, preserving order and rejecting conflicting targets."""
    if not isinstance(effects, (list, tuple)) or len(effects) > 100:
        raise ApplicationValidationError(copy_text("economy.effects.normalize_effects.text_01"))
    result: list[Effect] = []
    exclusive_targets: set[Hashable] = set()
    for original in effects:
        if not isinstance(original, dict) or original.get("kind") not in EFFECT_HANDLERS:
            raise ApplicationValidationError(copy_text("economy.effects.normalize_effects.text_02"))
        effect = dict(original)
        handler = EFFECT_HANDLERS[effect["kind"]]
        if set(effect) - (handler.fields | {"kind", "character_id"}):
            raise ApplicationValidationError(copy_text("economy.effects.normalize_effects.text_03"))
        positive_id(effect.get("character_id"))
        for key, value in effect.items():
            if key.endswith("_id") and value is not None:
                positive_id(value)
        normalized = handler.normalize(effect)
        target = handler.exclusive_target(normalized)
        if target is not None:
            if target in exclusive_targets:
                raise ApplicationValidationError(copy_text("economy.effects.normalize_effects.text_04"))
            exclusive_targets.add(target)
        result.append(normalized)
    return result
