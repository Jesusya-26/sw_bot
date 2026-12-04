"""Features retain their history when updated or removed."""

from collections.abc import Hashable
from copy import deepcopy
from typing import Any, cast

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.database import models as m
from sw_bot.messages import text as copy_text
from sw_bot.modules.economy.effect_handlers.contracts import (
    EffectChange,
    EffectContext,
    EffectHandler,
    FeatureEffect,
)
from sw_bot.modules.economy.effect_handlers.validation import positive_id, require_action
from sw_bot.modules.workflow.storage import add, one, utcnow
from sw_bot.shared.text import uppercase_initial


class FeatureHandler(EffectHandler[FeatureEffect]):
    """Apply additions and edits to character features while retaining retired records."""

    mutable_fields = frozenset({"feature_type", "name", "description"})
    fields = frozenset({"action", "feature_id", "expected_state"}) | mutable_fields
    model = m.RequestFeatureEffect

    def normalize(self, effect: dict[str, Any]) -> FeatureEffect:
        """Require an appropriate identifier or fields for the action and normalize its description."""
        require_action(effect, {"add", "update", "remove"}, "Неизвестное действие с особенностью.")
        if effect["action"] != "add":
            positive_id(effect.get("feature_id"))
        elif effect.get("feature_id") is not None:
            raise ApplicationValidationError(
                copy_text("economy.effect_handlers.feature.FeatureHandler.normalize.text_01")
            )
        if "expected_state" in effect:
            expected = effect["expected_state"]
            if (
                effect["action"] == "add"
                or not isinstance(expected, dict)
                or expected.keys() != self.mutable_fields
                or not all(isinstance(value, str) for value in expected.values())
            ):
                raise ApplicationValidationError("Проверь прежние значения особенности.")
        values = [effect.get(key) for key in ("feature_type", "name", "description")]
        if effect["action"] == "add" and not all(values):
            raise ApplicationValidationError(
                copy_text("economy.effect_handlers.feature.FeatureHandler.normalize.text_02")
            )
        if effect["action"] == "update" and not any(values):
            raise ApplicationValidationError(
                copy_text("economy.effect_handlers.feature.FeatureHandler.normalize.text_03")
            )
        if effect.get("feature_type") is not None and effect["feature_type"] not in {
            "unique_talent",
            "injury",
            "seal",
            "curse",
            "blessing",
            "title",
            "other",
        }:
            raise ApplicationValidationError(
                copy_text("economy.effect_handlers.feature.FeatureHandler.normalize.text_04")
            )
        if isinstance(effect.get("description"), str):
            effect = {**effect, "description": uppercase_initial(effect["description"])}
        for key, limit in (("name", 256), ("description", 10000)):
            value = effect.get(key)
            if value is not None and (
                not isinstance(value, str) or not value.strip() or len(value) > limit or "\x00" in value
            ):
                raise ApplicationValidationError("Проверь название и описание особенности.")
        return cast(FeatureEffect, effect)

    def exclusive_target(self, effect: FeatureEffect) -> Hashable | None:
        """Prevent conflicting changes to the same existing feature in one decision."""
        return ("feature", effect["feature_id"]) if effect["action"] != "add" else None

    async def project(
        self, context: EffectContext, effect: FeatureEffect
    ) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        """Load an existing active feature and compute the proposed values and active state."""
        before = None
        if effect["action"] != "add":
            before = await one(
                context.connection,
                m.CharacterFeature,
                m.CharacterFeature.feature_id == effect["feature_id"],
                m.CharacterFeature.character_id == effect["character_id"],
                lock=context.lock,
            )
            if not before or not before["is_active"]:
                raise ApplicationValidationError(
                    copy_text("economy.effect_handlers.feature.FeatureHandler.project.text_01")
                )
            if "expected_state" in effect and effect["expected_state"] != {
                key: before[key] for key in self.mutable_fields
            }:
                raise ConflictError("Особенность изменилась. Проверь её текущие значения.")
        after = deepcopy(before or {})
        after.update(
            {
                key: value
                for key, value in effect.items()
                if key in {"name", "description", "feature_type"} and value is not None
            }
        )
        after["is_active"] = effect["action"] != "remove"
        if effect["action"] == "update" and before.get("definition_id") is not None:
            # A personal variation belongs to the character, not the shared definition.
            after["definition_id"] = None
        return before, after

    async def apply(
        self, context: EffectContext, request_id: int, change: EffectChange[FeatureEffect], effect_id: int
    ) -> None:
        """Persist the projected feature or mark it inactive with a removal timestamp."""
        effect = change["effect"]
        if effect["action"] == "add":
            await add(
                context.connection,
                m.CharacterFeature,
                character_id=effect["character_id"],
                feature_type=effect["feature_type"],
                name=effect["name"],
                description=effect["description"],
                is_active=True,
            )
        else:
            changes = {
                key: effect[key] for key in ("feature_type", "name", "description") if effect.get(key) is not None
            }
            if effect["action"] == "remove":
                changes.update(is_active=False, removed_at=utcnow())
            elif change["before"].get("definition_id") is not None:
                changes["definition_id"] = change["after"]["definition_id"]
            await context.connection.execute(
                sa.update(m.CharacterFeature)
                .where(m.CharacterFeature.feature_id == effect["feature_id"])
                .values(**changes)
            )
