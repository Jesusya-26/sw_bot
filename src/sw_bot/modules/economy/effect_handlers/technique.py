"""Grant, remove and advance catalog techniques without calculating learning formulas."""

from collections.abc import Hashable
from typing import Any, cast

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.database import models as m
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.deletion import catalog_entry_available
from sw_bot.modules.catalogs.technique_access import require_access, visibility
from sw_bot.modules.economy.effect_handlers.contracts import (
    EffectChange,
    EffectContext,
    EffectHandler,
    TechniqueEffect,
)
from sw_bot.modules.economy.effect_handlers.validation import positive_id, require_action
from sw_bot.modules.workflow.storage import add, one

MAX_TRAINING_POSTS = 2**31 - 1
EDITABLE_STATES = ("learning", "known")


def _training_total(value: int | None) -> int | None:
    """Validate the accumulated count against the accepted PostgreSQL integer column."""
    if value is not None and (
        not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= MAX_TRAINING_POSTS
    ):
        raise ApplicationValidationError(copy_text("economy.effect_handlers.technique._training_total.text_01"))
    return value


def _tables(effect: TechniqueEffect):
    """Resolve the acquisition and catalog tables from the explicit technique kind."""
    if effect["technique_kind"] == "combat":
        return m.CharacterCombatTechnique, m.CombatTechnique, "combat_technique_id"
    return m.CharacterSocialTechnique, m.SocialTechnique, "social_technique_id"


def _state(target: dict, kind: str) -> dict:
    """Expose the acquisition status and any training progress in an effect snapshot."""
    state = {"status": target["status"]}
    if kind == "combat":
        state["training_posts"] = target["training_posts"]
    return state


class TechniqueHandler(EffectHandler[TechniqueEffect]):
    """Validate and apply combat and social technique acquisition changes."""

    fields = frozenset(
        {
            "action",
            "technique_kind",
            "combat_technique_id",
            "social_technique_id",
            "training_posts_delta",
            "learning_status",
            "initial_training_posts",
            "changes",
            "expected_state",
        }
    )
    model = m.RequestTechniqueEffect

    def normalize(self, effect: dict[str, Any]) -> TechniqueEffect:
        """Validate action-specific references, learning states and training counts."""
        require_action(effect, {"grant", "remove", "progress", "update"}, "Неизвестное действие с техникой.")
        kind = effect.get("technique_kind")
        if kind not in {"combat", "social"}:
            raise ApplicationValidationError(
                copy_text("economy.effect_handlers.technique.TechniqueHandler.normalize.text_01")
            )
        positive_id(effect.get(f"{kind}_technique_id"))
        other = "social" if kind == "combat" else "combat"
        if effect.get(f"{other}_technique_id") is not None:
            raise ApplicationValidationError(
                copy_text("economy.effect_handlers.technique.TechniqueHandler.normalize.text_02")
            )
        action = effect["action"]
        if action == "progress":
            if kind != "combat":
                raise ApplicationValidationError(
                    copy_text("economy.effect_handlers.technique.TechniqueHandler.normalize.text_03")
                )
            positive_id(effect.get("training_posts_delta"))
        elif effect.get("training_posts_delta") is not None:
            raise ApplicationValidationError(
                copy_text("economy.effect_handlers.technique.TechniqueHandler.normalize.text_04")
            )
        if action == "grant":
            status = effect.get("learning_status")
            status = "known" if status is None else status
            if not isinstance(status, str) or status not in {"known", "learning"}:
                raise ApplicationValidationError(
                    copy_text("economy.effect_handlers.technique.TechniqueHandler.normalize.text_05")
                )
            effect["learning_status"] = status
            initial = effect.get("initial_training_posts")
            if initial is not None and (
                kind != "combat" or isinstance(initial, bool) or not isinstance(initial, int) or initial < 0
            ):
                raise ApplicationValidationError(
                    copy_text("economy.effect_handlers.technique.TechniqueHandler.normalize.text_06")
                )
        elif effect.get("learning_status") is not None or effect.get("initial_training_posts") is not None:
            raise ApplicationValidationError(
                copy_text("economy.effect_handlers.technique.TechniqueHandler.normalize.text_07")
            )
        self._validate_editor_state(effect)
        return cast(TechniqueEffect, effect)

    @staticmethod
    def _validate_editor_state(effect):
        """Validate explicit replacements independently of legacy progress deltas."""
        action, kind = effect["action"], effect["technique_kind"]
        keys = {"status", "training_posts"} if kind == "combat" else {"status"}
        expected = effect.get("expected_state")
        if "expected_state" in effect:
            if (
                action not in {"update", "remove"}
                or not isinstance(expected, dict)
                or expected.keys() != keys
                or expected["status"] not in (*EDITABLE_STATES, "sealed")
            ):
                raise ApplicationValidationError("Проверь прежнее состояние техники.")
            _training_total(expected.get("training_posts"))
        changes = effect.get("changes")
        if action == "update":
            if (
                expected is None
                or not isinstance(changes, dict)
                or not changes
                or changes.keys() - keys
                or expected["status"] not in EDITABLE_STATES
                or ("status" in changes and changes["status"] not in EDITABLE_STATES)
            ):
                raise ApplicationValidationError("Проверь новое состояние техники.")
            _training_total(changes.get("training_posts"))
        elif "changes" in effect:
            raise ApplicationValidationError("Поля техники можно менять только при редактировании.")

    def exclusive_target(self, effect: TechniqueEffect) -> Hashable | None:
        """Identify exclusive acquisition changes while allowing ordered progress updates."""
        if effect["action"] == "progress":
            return None
        return (
            "technique",
            effect["character_id"],
            effect["technique_kind"],
            effect[f"{effect['technique_kind']}_technique_id"],
        )

    async def project(self, context: EffectContext, effect: TechniqueEffect) -> tuple[Any, Any]:
        """Validate the catalog and acquisition state, including access for new grants."""
        acquisition, catalog, key = _tables(effect)
        identifier = effect[key]
        identity = effect["character_id"], effect["technique_kind"], identifier
        previous = context.projected.get(("technique_action", *identity))
        if previous is not None and (previous != "progress" or effect["action"] != "progress"):
            raise ApplicationValidationError(
                copy_text("economy.effect_handlers.technique.TechniqueHandler.project.text_01")
            )
        context.projected[("technique_action", *identity)] = effect["action"]
        catalog_key = getattr(catalog, key)
        filters = [catalog_key == identifier, catalog_entry_available(effect["technique_kind"], catalog_key)]
        if effect["technique_kind"] == "social" and effect["action"] == "grant":
            filters.append(await visibility(context.connection, context.actor, kind="social"))
        if not await one(
            context.connection,
            catalog,
            *filters,
            lock=context.lock and effect["action"] == "grant",
        ):
            raise ApplicationValidationError(
                copy_text("economy.effect_handlers.technique.TechniqueHandler.project.text_02")
            )
        target = await one(
            context.connection,
            acquisition,
            acquisition.character_id == effect["character_id"],
            getattr(acquisition, key) == identifier,
            lock=context.lock,
        )
        if effect["action"] == "grant":
            await require_access(context.connection, identifier, effect["character_id"], kind=effect["technique_kind"])
            if target:
                raise ApplicationValidationError(
                    copy_text("economy.effect_handlers.technique.TechniqueHandler.project.text_03")
                )
            state = {"status": effect["learning_status"]}
            if effect["technique_kind"] == "combat":
                state["training_posts"] = _training_total(effect.get("initial_training_posts"))
            return None, state
        if not target:
            raise ApplicationValidationError(
                copy_text("economy.effect_handlers.technique.TechniqueHandler.project.text_04")
            )
        state = _state(target, effect["technique_kind"])
        if "expected_state" in effect and state != effect["expected_state"]:
            raise ConflictError("Состояние техники изменилось. Проверь текущие значения.")
        if effect["action"] == "remove":
            return state, None
        if effect["action"] == "update":
            await require_access(context.connection, identifier, effect["character_id"], kind=effect["technique_kind"])
            return state, {**state, **effect["changes"]}
        if target["training_posts"] is None:
            raise ApplicationValidationError(
                copy_text("economy.effect_handlers.technique.TechniqueHandler.project.text_05")
            )
        before, after = context.advance(
            ("technique", *identity), target["training_posts"], effect["training_posts_delta"]
        )
        return before, _training_total(after)

    async def apply(
        self, context: EffectContext, request_id: int, change: EffectChange[TechniqueEffect], effect_id: int
    ) -> None:
        """Persist the approved grant, removal or progress update in its acquisition table."""
        effect = change["effect"]
        acquisition, _, key = _tables(effect)
        conditions = acquisition.character_id == effect["character_id"], getattr(acquisition, key) == effect[key]
        if effect["action"] == "grant":
            await add(
                context.connection,
                acquisition,
                character_id=effect["character_id"],
                **{key: effect[key]},
                source_request_id=request_id,
                **change["after"],
            )
        elif effect["action"] == "remove":
            await context.connection.execute(sa.delete(acquisition).where(*conditions))
        elif effect["action"] == "update":
            await context.connection.execute(sa.update(acquisition).where(*conditions).values(**change["after"]))
        else:
            await context.connection.execute(
                sa.update(acquisition)
                .where(*conditions)
                .values(training_posts=acquisition.training_posts + effect["training_posts_delta"])
            )
