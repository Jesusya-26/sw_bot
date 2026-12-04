"""Validate one character's proposed changes without granting review privileges."""

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.messages import text as copy_text
from sw_bot.modules.economy.effect_handlers.contracts import EffectContext
from sw_bot.modules.economy.effect_handlers.registry import EFFECT_HANDLERS
from sw_bot.modules.economy.effects import normalize_effects
from sw_bot.modules.inventory.changes_validation import validate_inventory_projection
from sw_bot.modules.workflow.access import load_character_context


async def project_proposal(connection, actor, character_id, effects, *, lock=False, administrative=False):
    """Project ordered effects only after authorizing the entire proposal target."""
    character = await load_character_context(connection, actor, character_id, admin=administrative, lock=lock)
    if character["status"] != "active":
        raise ConflictError(copy_text("characters.batch_changes.BatchChangeService.compile.text_02"))
    normalized = normalize_effects(effects)
    if not normalized or any(effect["character_id"] != character_id for effect in normalized):
        raise ApplicationValidationError(copy_text("characters.batch_resolver.BatchResolver.prepare.text_01"))
    context = EffectContext(connection, actor, lock=lock)
    changes = []
    for effect in normalized:
        before, after = await EFFECT_HANDLERS[effect["kind"]].project(context, effect)
        changes.append({"effect": effect, "before": before, "after": after})
    await validate_inventory_projection(context, changes)
    return character, changes
