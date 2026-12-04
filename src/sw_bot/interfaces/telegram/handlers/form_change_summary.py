"""Show the proposed dossier changes and collect the final submission fields."""

from sw_bot.application.errors import ConflictError
from sw_bot.messages import text as copy_text

from .change_input import change_category_menu, open_batch
from .change_summary_view import show_change_summary
from .form_common import choose_state, describe_effects
from .form_target_dossier import target_prompt

_PAGE_SIZE = 8


async def choose_change_summary(message, services, telegram_id, state, value):
    """Edit one aspect of the proposal and return to its current summary."""
    data = dict(state.payload)
    if value == "more":
        await open_batch(message, services, telegram_id, data, state)
    elif value == "forms":
        await change_category_menu(message, services, telegram_id, data, state)
    elif value == "target":
        await target_prompt(message, services, telegram_id, data, state)
    elif value == "basis":
        await choose_state(
            message,
            services,
            telegram_id,
            "change_basis",
            data,
            copy_text("changes.summary.basis_prompt"),
            [
                (copy_text("form_effects._message_adjust_reason.text_03"), "existing"),
                (copy_text("form_effects._message_adjust_reason.text_04"), "url"),
                (copy_text("changes.summary.back"), "summary"),
            ],
            state,
            title=copy_text("form_effects._message_adjust_reason.text_05"),
        )
    elif isinstance(value, dict) and "remove_page" in value:
        await _remove_choices(message, services, telegram_id, state, value["remove_page"])
    elif isinstance(value, dict) and "remove" in value:
        effects = data["effects"]
        index = value["remove"]
        if not isinstance(index, int) or not 0 <= index < len(effects):
            raise ConflictError(copy_text("application._cancel_input.text_01"))
        data["effects"] = [*effects[:index], *effects[index + 1 :]]
        if not data["effects"]:
            await open_batch(message, services, telegram_id, data, state)
            return
        await show_change_summary(message, services, telegram_id, data, state)
    else:
        if value == "reason":
            data.pop("description", None)
        if value == "detach":
            data.pop("basis_post_id", None)
            data.pop("basis_url", None)
        await show_change_summary(message, services, telegram_id, data, state)


async def _remove_choices(message, services, telegram_id, state, page):
    """Page through existing changes so removal targets a single visible row."""
    effects = state.payload["effects"]
    start = page * _PAGE_SIZE
    values = []
    for index, effect in enumerate(effects[start : start + _PAGE_SIZE], start):
        description = await describe_effects(services, telegram_id, [effect])
        label = f"{index + 1}. {' · '.join(description.splitlines())}"
        values.append((label[:70], {"remove": index}))
    if page > 0:
        values.append((copy_text("dossier_pages.dossier_page.text_01"), {"remove_page": page - 1}))
    if start + _PAGE_SIZE < len(effects):
        values.append((copy_text("dossier_pages.dossier_page.text_02"), {"remove_page": page + 1}))
    values.append((copy_text("changes.summary.back"), "back"))
    await choose_state(
        message,
        services,
        telegram_id,
        "change_remove",
        state.payload,
        copy_text("changes.summary.remove_prompt"),
        values,
        state,
        title=copy_text("changes.summary.remove"),
    )
