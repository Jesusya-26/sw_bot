"""Exact deltas for the three independently stored stat components."""

from decimal import Decimal
from typing import Any, cast

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.database import models as m
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.deletion import catalog_entry_available
from sw_bot.modules.economy.effect_handlers.contracts import EffectChange, EffectContext, EffectHandler, StatEffect
from sw_bot.modules.economy.effect_handlers.validation import decimal_value, positive_id
from sw_bot.modules.workflow.storage import one


class StatHandler(EffectHandler[StatEffect]):
    """Apply signed deltas to the base, bonus or temporary component of a character stat."""

    fields = frozenset({"stat_type_id", "component", "delta", "mode", "value", "expected_value"})
    model = m.RequestStatEffect

    def normalize(self, effect: dict[str, Any]) -> StatEffect:
        """Validate the stat reference and convert the component delta to a decimal string."""
        positive_id(effect.get("stat_type_id"))
        if effect.get("component") not in {"base", "bonus", "temporary"}:
            raise ApplicationValidationError(copy_text("economy.effect_handlers.stat.StatHandler.normalize.text_01"))
        if effect.get("mode") == "set":
            if "expected_value" not in effect or "value" not in effect or "delta" in effect:
                raise ApplicationValidationError("Укажи новое и предыдущее значения характеристики.")
            if effect["value"] is None and effect["component"] == "base":
                raise ApplicationValidationError("Укажи базовое значение характеристики.")
            if effect["value"] is not None:
                effect["value"] = decimal_value(effect["value"])
        elif "mode" in effect or "value" in effect:
            raise ApplicationValidationError("Неизвестный способ изменения характеристики.")
        else:
            effect["delta"] = decimal_value(effect.get("delta"), nonzero=True)
        if effect.get("expected_value") is not None:
            effect["expected_value"] = decimal_value(effect["expected_value"])
        return cast(StatEffect, effect)

    async def project(self, context: EffectContext, effect: StatEffect) -> tuple[Decimal | None, Decimal | None]:
        """Validate the stat and compute its component value after all preceding effects."""
        definition = await one(
            context.connection,
            m.StatType,
            m.StatType.stat_type_id == effect["stat_type_id"],
            catalog_entry_available("element", m.StatType.element_id),
        )
        if definition is None:
            raise ApplicationValidationError(copy_text("economy.effect_handlers.stat.StatHandler.project.text_01"))
        stat = await one(
            context.connection,
            m.CharacterStat,
            m.CharacterStat.character_id == effect["character_id"],
            m.CharacterStat.stat_type_id == effect["stat_type_id"],
            lock=context.lock,
        )
        component = f"{effect['component']}_value"
        key = ("stat", effect["character_id"], effect["stat_type_id"], component)
        before = context.projected.get(key, stat[component] if stat else None)
        if "expected_value" in effect and before != _decimal_or_none(effect["expected_value"]):
            raise ConflictError("Характеристика изменилась. Проверь текущие значения.")
        if effect.get("mode") == "set":
            after = _decimal_or_none(effect["value"])
        else:
            if before is None:
                raise ApplicationValidationError(copy_text("economy.effect_handlers.stat.StatHandler.project.text_01"))
            after = before + Decimal(effect["delta"])
        if component == "base_value" and after is not None and after < 0:
            raise ApplicationValidationError(copy_text("economy.effect_handlers.stat.StatHandler.project.text_02"))
        if after is not None and abs(after) >= Decimal("1000000000"):
            raise ApplicationValidationError(copy_text("economy.effect_handlers.stat.StatHandler.project.text_03"))
        context.projected[key] = after
        return before, after

    async def apply(
        self, context: EffectContext, request_id: int, change: EffectChange[StatEffect], effect_id: int
    ) -> None:
        """Persist the projected component, creating the stat row when necessary."""
        effect = change["effect"]
        column = getattr(m.CharacterStat, f"{effect['component']}_value")
        result = await context.connection.execute(
            sa.update(m.CharacterStat)
            .where(
                m.CharacterStat.character_id == effect["character_id"],
                m.CharacterStat.stat_type_id == effect["stat_type_id"],
            )
            .values({column: change["after"]})
        )
        if result.rowcount == 0:
            await context.connection.execute(
                sa.insert(m.CharacterStat).values(
                    character_id=effect["character_id"],
                    stat_type_id=effect["stat_type_id"],
                    **{column.key: change["after"]},
                )
            )


def _decimal_or_none(value):
    """Keep unknown values distinct from a recorded zero."""
    return Decimal(value) if value is not None else None
