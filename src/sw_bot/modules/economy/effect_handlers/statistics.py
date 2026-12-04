"""Apply reviewed battle and mission counters without rewriting event history."""

from typing import cast

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.database import models as db
from sw_bot.modules.economy.effect_handlers.contracts import EffectHandler, StatisticsEffect
from sw_bot.modules.workflow.storage import add, one, utcnow

BATTLE_COUNTERS = ("wins", "losses", "draws")
MISSION_COUNTERS = ("success_count", "failure_count")
MISSION_RANKS = ("D", "C", "B", "A", "S")
MAX_COUNTER = 2**31 - 1


def _target(effect):
    """Resolve the actual counter row and key from its scope."""
    rank = effect["mission_rank"]
    model = db.CharacterBattleStatistic if rank is None else db.CharacterMissionStatistic
    identity = {"character_id": effect["character_id"]}
    if rank is not None:
        identity["mission_rank"] = rank
    return model, identity


class StatisticsHandler(EffectHandler[StatisticsEffect]):
    """Validate and apply one absolute total while preserving unknown values."""

    fields = frozenset({"mission_rank", "counter", "expected_count", "count"})
    model = db.RequestStatisticsEffect

    def normalize(self, effect):
        """Keep mission ranks, counter names and numbers within the game contract."""
        if self.fields - effect.keys():
            raise ApplicationValidationError("Укажи новый и предыдущий счётчики.")
        rank = effect["mission_rank"]
        if rank is None:
            allowed = BATTLE_COUNTERS
        elif rank in MISSION_RANKS:
            allowed = MISSION_COUNTERS
        else:
            raise ApplicationValidationError("Неизвестный ранг миссии.")
        if effect["counter"] not in allowed:
            raise ApplicationValidationError("Неизвестный счётчик.")
        for key in ("count", "expected_count"):
            value = effect[key]
            if value is not None and (
                not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= MAX_COUNTER
            ):
                raise ApplicationValidationError("Счётчик должен быть неотрицательным целым числом.")
        if effect["count"] == effect["expected_count"]:
            raise ApplicationValidationError("Значение счётчика не изменилось.")
        return cast(StatisticsEffect, effect)

    def exclusive_target(self, effect):
        """Keep each aggregate counter to one operation per request."""
        return ("statistics", effect["character_id"], effect["mission_rank"], effect["counter"])

    async def project(self, context, effect):
        """Reject a correction if a newer request or recorded result changed the total."""
        model, identity = _target(effect)
        row = await one(
            context.connection,
            model,
            *(getattr(model, key) == value for key, value in identity.items()),
            lock=context.lock,
        )
        before = row[effect["counter"]] if row else None
        if before != effect["expected_count"]:
            raise ConflictError("Статистика изменилась. Проверь текущие счётчики.")
        return before, effect["count"]

    async def apply(self, context, request_id, change, effect_id):
        """Persist only the reviewed column, creating the aggregate row when needed."""
        effect = change["effect"]
        model, identity = _target(effect)
        values = {effect["counter"]: change["after"]}
        result = await context.connection.execute(
            sa.update(model).filter_by(**identity).values(**values, updated_at=utcnow())
        )
        if result.rowcount == 0:
            await add(context.connection, model, **identity, **values)
