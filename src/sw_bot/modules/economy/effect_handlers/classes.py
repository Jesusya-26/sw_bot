"""Class grants and revocation of one specific acquisition."""

from collections.abc import Hashable
from typing import Any, cast

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.database import models as m
from sw_bot.messages import text as copy_text
from sw_bot.modules.economy.effect_handlers.contracts import ClassEffect, EffectChange, EffectContext, EffectHandler
from sw_bot.modules.economy.effect_handlers.validation import positive_id, require_action
from sw_bot.modules.workflow.storage import add, one, utcnow


class ClassHandler(EffectHandler[ClassEffect]):
    """Grant a class or revoke one recorded acquisition while preserving its history."""

    fields = frozenset({"class_id", "action", "character_class_id"})
    model = m.RequestClassEffect

    def normalize(self, effect: dict[str, Any]) -> ClassEffect:
        """Require a catalog class and, for revocations, the specific acquisition identifier."""
        positive_id(effect.get("class_id"))
        require_action(effect, {"add", "remove"}, "Допускается выдача или снятие.")
        if effect["action"] == "remove":
            positive_id(effect.get("character_class_id"))
        elif effect.get("character_class_id") is not None:
            raise ApplicationValidationError(
                copy_text("economy.effect_handlers.classes.ClassHandler.normalize.text_01")
            )
        return cast(ClassEffect, effect)

    def exclusive_target(self, effect: ClassEffect) -> Hashable | None:
        """Prevent two revocations of the same acquisition in one decision."""
        return ("class", effect["character_class_id"]) if effect["action"] == "remove" else None

    async def project(self, context: EffectContext, effect: ClassEffect) -> tuple[bool, bool]:
        """Validate the active catalog entry or the character's specific acquisition before approval."""
        if effect["action"] == "add":
            target = await one(context.connection, m.ShinobiClass, m.ShinobiClass.class_id == effect["class_id"])
            if not target or not target["is_active"]:
                raise ApplicationValidationError(
                    copy_text("economy.effect_handlers.classes.ClassHandler.project.text_01")
                )
        else:
            target = await one(
                context.connection,
                m.CharacterClass,
                m.CharacterClass.character_class_id == effect["character_class_id"],
                m.CharacterClass.character_id == effect["character_id"],
                m.CharacterClass.class_id == effect["class_id"],
                lock=context.lock,
            )
            if not target or not target["is_active"]:
                raise ApplicationValidationError(
                    copy_text("economy.effect_handlers.classes.ClassHandler.project.text_02")
                )
        return effect["action"] == "remove", effect["action"] == "add"

    async def apply(
        self, context: EffectContext, request_id: int, change: EffectChange[ClassEffect], effect_id: int
    ) -> None:
        """Create an acquisition or mark the existing acquisition inactive with revocation evidence."""
        effect = change["effect"]
        if effect["action"] == "add":
            await add(
                context.connection,
                m.CharacterClass,
                character_id=effect["character_id"],
                class_id=effect["class_id"],
                is_active=True,
                source_request_id=request_id,
            )
        else:
            await context.connection.execute(
                sa.update(m.CharacterClass)
                .where(m.CharacterClass.character_class_id == effect["character_class_id"])
                .values(is_active=False, revoked_at=utcnow(), revoked_request_id=request_id)
            )
