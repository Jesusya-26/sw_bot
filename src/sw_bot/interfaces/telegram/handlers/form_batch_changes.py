"""Collect multiline commands into the existing reviewed dossier-change draft."""

from copy import deepcopy

from sw_bot.application.errors import ConflictError
from sw_bot.messages import text as copy_text

from .change_input import CATEGORIES, HINTS, batch_input, change_category_menu, effect_menu, open_batch, without_batch
from .change_summary_view import show_change_summary
from .form_common import choose_state, describe_effects, state_set
from .form_effects import _choice_effect_kind
from .form_target_dossier import target_prompt
from .navigation import character_card

ISSUES_PER_PAGE = 5


async def _help(message, services, telegram_id, payload, previous):
    """Keep text input active while showing all command grammars on demand."""
    text = (
        copy_text("form_batch_changes._help.text_01")
        + "\n\n".join(label + ":\n" + HINTS[key] for key, label in CATEGORIES.items())
        + copy_text("form_batch_changes._help.text_02")
    )
    await choose_state(
        message,
        services,
        telegram_id,
        "batch_text",
        {**payload, "batch_help_return": previous.step},
        text,
        [(copy_text("form_batch_changes._help.text_03"), "help_back")],
        previous,
        title=copy_text("form_batch_changes._help.text_04"),
    )


async def _issues(message, services, telegram_id, payload, previous, page=0):
    """Display line-specific problems returned by the change compiler."""
    issues = payload["batch_issues"]
    pages = max(1, (len(issues) + ISSUES_PER_PAGE - 1) // ISSUES_PER_PAGE)
    if not 0 <= page < pages:
        raise ConflictError(copy_text("form_batch_changes._issues.text_01"))
    lines = [copy_text("form_batch_changes._issues.text_02")]
    for issue in issues[page * ISSUES_PER_PAGE : (page + 1) * ISSUES_PER_PAGE]:
        title = (
            copy_text("form_batch_changes._issues.text_03", line_number=issue["line_number"])
            if issue["line_number"]
            else copy_text("form_batch_changes._issues.text_04")
        )
        source = issue["line"]
        shown = source[:90] + ("…" if len(source) > 90 else "")
        lines.append(title + (": " + shown if shown else "") + "\n" + issue["message"][:300])
    values = []
    if page:
        values.append((copy_text("form_batch_changes._issues.text_05"), {"page": page - 1}))
    if page + 1 < pages:
        values.append((copy_text("form_batch_changes._issues.text_06"), {"page": page + 1}))
    values += [
        (copy_text("presentation.main_keyboard.text_04"), "help"),
        (copy_text("form_batch_changes._issues.text_08"), "retry"),
        (copy_text("form_batch_changes._issues.text_09"), "cancel"),
    ]
    await choose_state(
        message,
        services,
        telegram_id,
        "batch_text",
        {**payload, "batch_page": page},
        "\n\n".join(lines),
        values,
        previous,
        title=(
            copy_text("form_batch_changes._issues.text_10", value=page + 1, pages=pages)
            if pages > 1
            else copy_text("form_batch_changes._issues.text_11")
        ),
    )


async def _compile(message, services, telegram_id, payload, previous, *, accepting=False):
    """Compile the submitted changes against the current dossier and catalog."""
    data = deepcopy(payload)
    result = await services.batch_changes.compile(
        telegram_id=telegram_id,
        character_id=data["character_id"],
        category=data["batch_category"],
        text=data["batch_text"],
        existing_effects=data.get("effects", []),
    )
    if result.issues:
        data.pop("batch_effects", None)
        data["batch_issues"] = [
            {"line_number": issue.line_number, "line": issue.line, "message": issue.message} for issue in result.issues
        ]
        await _issues(message, services, telegram_id, data, previous)
        return
    effects = list(result.effects)
    if not accepting and data.get("mode") in {"proposal", "post"}:
        draft = without_batch(data)
        draft["effects"] = [*draft.get("effects", []), *effects]
        await show_change_summary(message, services, telegram_id, draft, previous)
        return
    if accepting and effects == data.get("batch_effects"):
        draft = without_batch(data)
        draft["effects"] = [*draft.get("effects", []), *effects]
        await effect_menu(message, services, telegram_id, draft, previous)
        return
    notice = copy_text("form_batch_changes._compile.text_01") if accepting else ""
    data.update(batch_effects=effects, batch_line_count=result.line_count)
    await choose_state(
        message,
        services,
        telegram_id,
        "batch_preview",
        data,
        notice
        + copy_text("form_batch_changes._compile.text_02", line_count=result.line_count, value=len(effects))
        + await describe_effects(services, telegram_id, effects)
        + copy_text("form_batch_changes._compile.text_03"),
        [
            (copy_text("form_batch_changes._compile.text_04"), "apply"),
            (copy_text("form_batch_changes._issues.text_08"), "retry"),
            (copy_text("presentation.main_keyboard.text_04"), "help"),
            (copy_text("form_batch_changes._issues.text_09"), "cancel"),
        ],
        previous,
        title=copy_text("form_batch_changes._compile.text_08"),
    )


async def choose_batch(message, services, telegram_id, state, value):
    """Revalidate confirmation and reject old buttons through the ordinary form revision."""
    data = deepcopy(state.payload)
    if value == "cancel":
        if data.get("change_input") == "message":
            await state_set(services, telegram_id, "change_idle", without_batch(data), state)
            await character_card(message, services, telegram_id, data["character_id"])
        else:
            await effect_menu(message, services, telegram_id, without_batch(data), state)
    elif value == "help":
        await _help(message, services, telegram_id, data, state)
    elif value == "help_back":
        return_step = data.pop("batch_help_return", "batch_text")
        if return_step == "batch_preview":
            await _compile(message, services, telegram_id, data, state)
        elif data.get("batch_issues"):
            await _issues(message, services, telegram_id, data, state, data.get("batch_page", 0))
        else:
            await batch_input(message, services, telegram_id, data, state)
    elif value == "forms":
        await change_category_menu(message, services, telegram_id, without_batch(data), state)
    elif value == "target":
        await target_prompt(message, services, telegram_id, without_batch(data), state)
    elif value == "submit":
        await _choice_effect_kind(message, services, telegram_id, state, "done")
    elif value == "undo":
        data["effects"] = data.get("effects", [])[:-1]
        await batch_input(message, services, telegram_id, data, state)
    elif value == "category":
        await open_batch(message, services, telegram_id, data, state)
    elif value == "retry":
        await batch_input(message, services, telegram_id, data, state)
    elif value == "apply":
        if state.step != "batch_preview" or not data.get("batch_effects"):
            raise ConflictError(copy_text("form_batch_changes.choose_batch.text_01"))
        await _compile(message, services, telegram_id, data, state, accepting=True)
    elif isinstance(value, dict) and "page" in value:
        await _issues(message, services, telegram_id, data, state, value["page"])
    elif isinstance(value, str) and value in CATEGORIES:
        await batch_input(message, services, telegram_id, {**without_batch(data), "batch_category": value}, state)
    else:
        raise ConflictError(copy_text("form_batch_changes.choose_batch.text_02"))


async def message_batch(message, services, telegram_id, state, text):
    """Compile a complete replacement of the current multiline input, never a partial prefix."""
    await _compile(message, services, telegram_id, {**state.payload, "batch_text": text}, state)
