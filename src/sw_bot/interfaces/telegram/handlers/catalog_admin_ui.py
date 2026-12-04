"""Shared display and revision-bound controls for catalog administration."""

import json

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.interfaces.telegram.display_values import value_label
from sw_bot.interfaces.telegram.presentation import VALUE_LABELS
from sw_bot.messages import text as copy_text

from .form_common import choose_state

KIND_TITLES = {
    "combat": copy_text("dossier_view.text_03"),
    "social": copy_text("dossier_view.text_04"),
    "item": copy_text("catalog_admin_ui.text_03"),
    "clan": copy_text("catalog_admin_ui.text_04"),
    "element": copy_text("catalog_admin_ui.text_05"),
}
PAGE_SIZE = 6


def value_text(value, field=None):
    """Format an editable catalog value for the administration form."""
    if value is None:
        return copy_text("dossier_view._text.text_01")
    if isinstance(value, bool):
        return (
            copy_text("inventory_effects._value.text_02")
            if value
            else copy_text("inventory_effects.compact_effect_blocks.text_02")
        )
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, indent=2)
    if isinstance(value, str):
        if (field or "").rsplit(".", 1)[-1] in {"name", "description", "code", "source_url", "source_sha256"}:
            return value
        translated = value_label(value, field)
        return VALUE_LABELS.get(translated, translated)
    return str(value)


async def require_admin(services, telegram_id):
    """Require access to the global catalog administration tools."""
    actor = await services.identity.get_actor(telegram_id=telegram_id)
    if not actor.is_superadmin:
        raise ApplicationValidationError(copy_text("catalog_admin_ui.require_admin.text_01"))


async def screen(message, services, telegram_id, payload, title, body, values, previous=None, *, step="catalog_admin"):
    # The adapter passes its message, services, trusted actor, and persisted dialogue separately.
    # pylint: disable=too-many-arguments,too-many-positional-arguments
    """Render a catalog administration screen with the supplied action rows."""
    return await choose_state(
        message,
        services,
        telegram_id,
        step,
        {**payload, "catalog_admin": True},
        body,
        values,
        previous,
        title=title,
    )
