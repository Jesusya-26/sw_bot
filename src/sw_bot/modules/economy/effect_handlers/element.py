"""Element membership changes require the expected current membership."""

import re
from collections.abc import Hashable
from typing import Any, cast

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.database import models as m
from sw_bot.messages import text as copy_text
from sw_bot.modules.economy.effect_handlers.contracts import (
    EffectChange,
    EffectContext,
    EffectHandler,
    ElementEffect,
)
from sw_bot.modules.economy.effect_handlers.validation import positive_id, require_action
from sw_bot.modules.workflow.storage import add, one


class ElementHandler(EffectHandler[ElementEffect]):
    """Maintain character element membership against the active decision snapshot."""

    fields = frozenset({"element_id", "action", "grant_type", "stage_code", "expected_stage_code"})
    model = m.RequestElementEffect

    def normalize(self, effect: dict[str, Any]) -> ElementEffect:
        """Validate the element identifier and the grant or removal action."""
        positive_id(effect.get("element_id"))
        require_action(effect, {"add", "remove", "update"}, "Допускается выдача, снятие или изменение стадии.")
        action = effect["action"]
        for field in ("stage_code", "expected_stage_code"):
            value = effect.get(field)
            if value is not None and (not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value)):
                raise ApplicationValidationError("Выбери стадию из справочника.")
        if action == "update":
            if not effect.get("stage_code") or "expected_stage_code" not in effect or effect.get("grant_type"):
                raise ApplicationValidationError("Для изменения нужно указать новую и текущую стадии.")
        elif effect.get("expected_stage_code") is not None or action == "remove" and effect.get("stage_code"):
            raise ApplicationValidationError("Эта операция не принимает стадию.")
        return cast(ElementEffect, effect)

    def exclusive_target(self, effect: ElementEffect) -> Hashable:
        """Allow only one membership change for a character and element per decision."""
        return "element", effect["character_id"], effect["element_id"]

    async def project(self, context: EffectContext, effect: ElementEffect):
        """Confirm the catalog element exists and the current membership matches the operation."""
        target = await one(
            context.connection,
            m.CharacterElement,
            m.CharacterElement.character_id == effect["character_id"],
            m.CharacterElement.element_id == effect["element_id"],
            lock=context.lock,
        )
        action = effect["action"]
        if bool(target) == (action == "add"):
            raise ApplicationValidationError(
                copy_text("economy.effect_handlers.element.ElementHandler.project.text_01")
            )
        element = await one(
            context.connection, m.Element, m.Element.element_id == effect["element_id"], lock=context.lock
        )
        if not element:
            raise ApplicationValidationError(
                copy_text("economy.effect_handlers.element.ElementHandler.project.text_02")
            )
        if stage := effect.get("stage_code"):
            names = {item["code"]: item["name"] for item in element["stages"]}
            if stage not in names:
                raise ApplicationValidationError("Этой стадии больше нет в справочнике.")
            current = target["stage_code"] if target else None
            if action == "update" and effect["expected_stage_code"] != current:
                raise ConflictError("Стадия уже изменилась. Проверь заявку по актуальному досье.")
            if current == stage:
                raise ApplicationValidationError("Эта стадия уже указана в досье.")
            return names.get(current) or "Стадия не указана", names[stage]
        return action == "remove", action == "add"

    async def apply(
        self, context: EffectContext, request_id: int, change: EffectChange[ElementEffect], effect_id: int
    ) -> None:
        """Add or remove the validated character-element association."""
        effect = change["effect"]
        if effect["action"] == "add":
            await add(
                context.connection,
                m.CharacterElement,
                character_id=effect["character_id"],
                element_id=effect["element_id"],
                grant_type=effect.get("grant_type") or "approved",
                stage_code=effect.get("stage_code"),
            )
        elif effect["action"] == "update":
            await context.connection.execute(
                sa.update(m.CharacterElement)
                .where(
                    m.CharacterElement.character_id == effect["character_id"],
                    m.CharacterElement.element_id == effect["element_id"],
                )
                .values(stage_code=effect["stage_code"])
            )
        else:
            await context.connection.execute(
                sa.delete(m.CharacterElement).where(
                    m.CharacterElement.character_id == effect["character_id"],
                    m.CharacterElement.element_id == effect["element_id"],
                )
            )
