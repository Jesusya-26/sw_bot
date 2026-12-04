"""Reputation deltas never invent a missing initial value."""

from decimal import Decimal
from typing import Any, cast

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.database import models as m
from sw_bot.messages import text as copy_text
from sw_bot.modules.economy.effect_handlers.contracts import (
    EffectChange,
    EffectContext,
    EffectHandler,
    ReputationEffect,
)
from sw_bot.modules.economy.effect_handlers.validation import decimal_value, positive_id
from sw_bot.modules.workflow.storage import one


class ReputationHandler(EffectHandler[ReputationEffect]):
    """Accumulate reputation changes for one character and village."""

    fields = frozenset({"village_id", "delta", "expected_value"})
    model = m.RequestReputationEffect

    def normalize(self, effect: dict[str, Any]) -> ReputationEffect:
        """Validate the village reference and serialize the signed reputation delta."""
        positive_id(effect.get("village_id"))
        effect["delta"] = decimal_value(effect.get("delta"), nonzero=True)
        if "expected_value" in effect:
            effect["expected_value"] = decimal_value(effect["expected_value"])
        return cast(ReputationEffect, effect)

    async def project(self, context: EffectContext, effect: ReputationEffect) -> tuple[Decimal, Decimal]:
        """Project the change over preceding effects on the same village reputation."""
        reputation = await one(
            context.connection,
            m.CharacterReputation,
            m.CharacterReputation.character_id == effect["character_id"],
            m.CharacterReputation.village_id == effect["village_id"],
            lock=context.lock,
        )
        if reputation is None or reputation["value"] is None:
            raise ApplicationValidationError(
                copy_text("economy.effect_handlers.reputation.ReputationHandler.project.text_01")
            )
        key = ("reputation", effect["character_id"], effect["village_id"])
        before = context.projected.get(key, reputation["value"])
        if "expected_value" in effect and before != Decimal(effect["expected_value"]):
            raise ConflictError("Репутация изменилась. Проверь текущее значение.")
        after = before + Decimal(effect["delta"])
        decimal_value(after)
        context.projected[key] = after
        return before, after

    async def apply(
        self, context: EffectContext, request_id: int, change: EffectChange[ReputationEffect], effect_id: int
    ) -> None:
        """Write the projected total to the character's village reputation row."""
        effect = change["effect"]
        await context.connection.execute(
            sa.update(m.CharacterReputation)
            .where(
                m.CharacterReputation.character_id == effect["character_id"],
                m.CharacterReputation.village_id == effect["village_id"],
            )
            .values(value=m.CharacterReputation.value + Decimal(effect["delta"]))
        )
