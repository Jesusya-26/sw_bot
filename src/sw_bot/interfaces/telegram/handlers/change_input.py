"""Open the initial screens for typed and message-based dossier changes."""

from copy import deepcopy

from sw_bot.messages import text as copy_text

from .change_summary_view import show_change_summary, target_admin_mode
from .form_common import KIND_LABELS, choose_state, describe_effects

CATEGORIES = {
    "inventory": copy_text("catalog_admin_ui.text_03"),
    "combat": copy_text("dossier_view.text_03"),
    "social": copy_text("dossier_view.text_04"),
    "stat": copy_text("dossier_view.text_05"),
}
HINTS = {
    "inventory": (copy_text("form_batch_changes.text_05")),
    "combat": (copy_text("form_batch_changes.text_06")),
    "social": (copy_text("form_batch_changes.text_07")),
    "stat": (copy_text("form_batch_changes.text_08")),
}
_BATCH_KEYS = frozenset(
    {
        "batch_category",
        "batch_text",
        "batch_effects",
        "batch_issues",
        "batch_page",
        "batch_line_count",
        "batch_help_return",
    }
)
MIXED_HINT = copy_text("changes.intro")


def without_batch(payload):
    """Leave the original proposal intact when accepting or cancelling a package."""
    return {key: value for key, value in deepcopy(payload).items() if key not in _BATCH_KEYS}


async def open_batch(message, services, telegram_id, payload, previous=None):
    """Open the shared message input without requiring a separate category choice."""
    await services.character_queries.get_dossier(
        telegram_id=telegram_id, character_id=payload["character_id"], sections=()
    )
    await batch_input(message, services, telegram_id, {**without_batch(payload), "batch_category": "mixed"}, previous)


async def batch_input(message, services, telegram_id, payload, previous):
    """Ask the player to enter the dossier changes in one message."""
    data = {
        key: value
        for key, value in deepcopy(payload).items()
        if key not in {"batch_effects", "batch_issues", "batch_page"}
    }
    category = data["batch_category"]
    if category == "mixed":
        values = [(copy_text("presentation.main_keyboard.text_04"), "help")]
        if data.get("effects"):
            values += [
                (copy_text("form_batch_changes._input.text_02"), "submit"),
                (copy_text("form_batch_changes._input.text_03"), "undo"),
            ]
        if data.get("mode") == "proposal":
            values.append((copy_text("form_batch_changes._input.text_04"), "forms"))
            if await target_admin_mode(services, telegram_id, data["character_id"]) is not None:
                values.append((copy_text("changes.target.title"), "target"))
        values.append((copy_text("dossier_pages.dossier_page.text_01"), "cancel"))
        summary = (
            copy_text("form_batch_changes._input.text_06", value=len(data["effects"])) if data.get("effects") else ""
        )
        await choose_state(
            message,
            services,
            telegram_id,
            "batch_text",
            data,
            summary + MIXED_HINT,
            values,
            previous,
            title=copy_text("form_batch_changes._input.text_07"),
        )
        return
    await choose_state(
        message,
        services,
        telegram_id,
        "batch_text",
        data,
        copy_text("form_batch_changes._input.text_08")
        + HINTS[category]
        + copy_text("form_batch_changes._input.text_09"),
        [
            (copy_text("form_batch_changes._input.text_10"), "category"),
            (copy_text("form_batch_changes._input.text_11"), "cancel"),
        ],
        previous,
        title=copy_text("form_batch_changes._input.text_12") + CATEGORIES[category],
    )


async def change_category_menu(message, services, telegram_id, payload, previous):
    """Keep detailed forms available as a secondary path for all supported changes."""
    dossier = await services.character_queries.get_dossier(
        telegram_id=telegram_id, character_id=payload["character_id"], sections=()
    )
    actor = await services.identity.get_actor(telegram_id=telegram_id)
    values = [
        (copy_text("form_batch_changes._help.text_03"), "batch"),
        (copy_text("dossier_view._overview.text_08"), "profile"),
        (copy_text("dossier_view.text_05"), "stat"),
        (copy_text("catalog_admin_ui.text_03"), "inventory"),
        (copy_text("presentation.text_06"), "technique"),
        (copy_text("form_changes.change_category_menu.text_06"), "development"),
        (copy_text("form_changes.change_category_menu.text_07"), "feature"),
        (copy_text("form_changes.change_category_menu.text_08"), "resources"),
        (copy_text("style.text_25"), "missions"),
    ]
    if actor.is_superadmin or dossier.village_id in actor.admin_village_ids:
        values.append((copy_text("form_changes.change_category_menu.text_10"), "status"))
    if (
        payload.get("mode") == "proposal"
        and await target_admin_mode(services, telegram_id, payload["character_id"], dossier=dossier) is not None
    ):
        values.insert(1, (copy_text("changes.target.title"), "target"))
    if payload.get("effects"):
        values.insert(
            0, (copy_text("form_changes.change_category_menu.text_11", value=len(payload["effects"])), "resume")
        )
    await choose_state(
        message,
        services,
        telegram_id,
        "change_kind",
        payload,
        copy_text("form_changes.change_category_menu.text_12"),
        values,
        previous,
        title=copy_text("form_batch_changes._input.text_07"),
    )


async def effect_menu(message, services, telegram_id, payload, previous=None):
    """Render the available effect kinds for the current request workflow."""
    if payload.get("change_input") == "message":
        if payload.get("effects"):
            await show_change_summary(message, services, telegram_id, payload, previous, recover=previous is None)
            return
        await open_batch(message, services, telegram_id, payload, previous)
        return
    values = [
        (copy_text("form_effects.effect_menu.text_01"), "batch"),
        *[(label, kind) for kind, label in KIND_LABELS.items()],
    ] + [
        (copy_text("form_batch_changes._input.text_03"), "undo"),
        (copy_text("form_batch_changes._input.text_02"), "done"),
    ]
    await choose_state(
        message,
        services,
        telegram_id,
        "effect_kind",
        payload,
        (
            copy_text("form_effects.effect_menu.text_04")
            + await describe_effects(services, telegram_id, payload["effects"])
            if payload.get("effects")
            else copy_text("form_effects.effect_menu.text_05")
        ),
        values,
        previous,
        title=copy_text("form_effects.effect_menu.text_06"),
    )
