"""Compose reviewed dossier changes using explicit, persistent typed forms."""

from copy import deepcopy

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.interfaces.telegram.controls import number
from sw_bot.interfaces.telegram.controls import send as say
from sw_bot.interfaces.telegram.style import card as message_card
from sw_bot.interfaces.telegram.text import in_workspace
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.element_controls import control_stat_label
from sw_bot.modules.characters.stat_groups import STAT_GROUPS, stat_group
from sw_bot.modules.workflow.contracts import normalize_post_url, post_links

from .change_input import effect_menu, open_batch
from .change_summary_view import show_change_summary, summary_back
from .form_change_summary import choose_change_summary
from .form_common import (
    DISPLAY,
    KIND_LABELS,
    LABELS,
    OPTIONS,
    catalog_entry_label,
    choose_state,
    describe_effect_changes,
    describe_effects,
    finish_post_draft,
    lookup_choice,
    review_input_controls,
    state_set,
    typed_value,
)
from .form_inventory import inventory_question
from .form_review import review_card
from .form_target_dossier import submit_target
from .navigation import request_card

INPUT_HINTS = {
    "amount_ryo": copy_text("form_effects.text_01"),
    "delta": copy_text("form_effects.text_01"),
    "training_posts_delta": copy_text("form_effects.text_03"),
    "initial_training_posts": copy_text("form_effects.text_04"),
}
STAT_LABELS_BY_KIND = {"talent": "Таланты", "skill": "Навыки", "chakra_control": "Контроль чакры"}


async def effect_question(message, services, telegram_id, payload, previous=None):
    """Select the prompt and choices needed for the next effect field."""
    effect = payload["effect"]
    if effect["kind"] == "inventory":
        await inventory_question(message, services, telegram_id, payload, previous)
        return
    technique_scope = payload.get("_technique_scope")
    if effect["kind"] == "technique":
        if effect.get("action") == "progress":
            effect["technique_kind"] = "combat"
        elif technique_scope:
            effect["technique_kind"] = technique_scope
    schema = {
        "wallet": ["amount_ryo"],
        "stat": ["stat_type_id", "component", "delta"],
        "reputation": ["village_id", "delta"],
        "class": ["action", "class_id"] if effect.get("action") != "remove" else ["action", "character_class_id"],
        "element": ["action", "element_id"],
        "feature": (
            ["action", "feature_type", "name", "description"]
            if effect.get("action", "add") == "add"
            else (
                ["action", "feature_id", "feature_type", "name", "description"]
                if effect.get("action") == "update"
                else ["action", "feature_id"]
            )
        ),
        "technique": _technique_fields(effect),
    }[effect["kind"]]
    field = next((field for field in schema if field not in effect), None)
    if field is None:
        effects = [*payload.get("effects", []), effect]
        if payload.get("mode") in {"proposal", "post"}:
            await services.dossier_changes.preview_changes(
                telegram_id=telegram_id, character_id=payload["character_id"], effects=effects
            )
        else:
            await services.workflow.validate_effects(telegram_id=telegram_id, effects=effects)
        await effect_menu(
            message,
            services,
            telegram_id,
            {
                key: value
                for key, value in {**payload, "effects": effects}.items()
                if key not in {"effect", "field", "choices", "_technique_scope"}
            },
            previous,
        )
        return
    data = {**payload, "field": field}
    if field == "action" and effect["kind"] == "technique":
        await choose_state(
            message,
            services,
            telegram_id,
            "effect_value",
            data,
            copy_text("form_effects.effect_question.text_01"),
            [
                (copy_text("form_common.text_35"), "grant"),
                *(
                    [(copy_text("form_effects.effect_question.text_03"), "progress")]
                    if technique_scope != "social"
                    else []
                ),
                (copy_text("form_effects.effect_question.text_04"), "remove"),
            ],
            previous,
            title=copy_text("presentation.text_06"),
        )
        return
    if field in OPTIONS:
        values = [
            (DISPLAY.get(value, value), value)
            for value in (
                OPTIONS[field] if field != "action" or effect["kind"] != "feature" else ("add", "update", "remove")
            )
        ]
        await choose_state(
            message,
            services,
            telegram_id,
            "effect_value",
            data,
            copy_text("form_effects.effect_question.select_value", field=LABELS.get(field, field)),
            values,
            previous,
            title=KIND_LABELS[effect["kind"]],
        )
        return
    lookup = {
        "stat_type_id": "stat",
        "village_id": "village",
        "class_id": "class",
        "element_id": "element",
        **(
            {"combat_technique_id": "combat", "social_technique_id": "social"}
            if effect.get("action") == "grant"
            else {}
        ),
    }.get(field)
    if lookup:
        if lookup == "stat":
            await _stat_picker(message, services, telegram_id, data, previous)
        else:
            await lookup_choice(message, services, telegram_id, data, lookup, "effect_value", previous)
        return
    if field in {"feature_id", "character_class_id", "combat_technique_id", "social_technique_id"}:
        section = {"feature_id": "features", "character_class_id": "development"}.get(field, "techniques")
        dossier = await services.character_queries.get_dossier(
            telegram_id=telegram_id, character_id=effect["character_id"], sections=(section,)
        )
        rows = (
            dossier.sections["features"]
            if field == "feature_id"
            else (
                dossier.sections["development"]["classes"]
                if field == "character_class_id"
                else dossier.sections["techniques"]["social" if field == "social_technique_id" else "combat"]
            )
        )
        values = [
            (
                catalog_entry_label("combat" if field == "combat_technique_id" else None, row)
                + (
                    copy_text("form_effects.effect_question.text_06", value=index + 1)
                    if field == "character_class_id"
                    else ""
                ),
                {key: row[key] for key in (field, "class_id") if key in row},
            )
            for index, row in enumerate(rows)
            if row.get("is_active", True)
        ]
        await choose_state(
            message,
            services,
            telegram_id,
            "effect_value",
            data,
            (
                copy_text("form_effects.effect_question.text_07")
                if values
                else copy_text("form_effects.effect_question.text_08")
            ),
            values,
            previous,
            title=KIND_LABELS[effect["kind"]],
        )
        return
    previous = await state_set(services, telegram_id, "effect_text", data, previous)
    await say(
        message,
        message_card(
            LABELS.get(field, field), INPUT_HINTS.get(field, copy_text("form_effects.effect_question.text_09"))
        ),
        review_input_controls(previous),
    )


async def _stat_picker(message, services, telegram_id, data, previous, *, page=0):  # pylint: disable=too-many-arguments
    """Page through the subject's recorded stats in catalog order within each category."""
    dossier = await services.character_queries.get_dossier(
        telegram_id=telegram_id, character_id=data["effect"]["character_id"], sections=("stats",)
    )
    recorded = [
        stat
        for stat in dossier.sections.get("stats", ())
        if any(stat.get(field) is not None for field in ("base_value", "bonus_value", "stored_temporary_value"))
    ]
    pages = []
    size = 8
    for kind in STAT_GROUPS:
        group = [stat for stat in recorded if stat_group(stat) == kind]
        pages.extend((STAT_LABELS_BY_KIND[kind], group[index : index + size]) for index in range(0, len(group), size))
    page = max(0, min(page, len(pages) - 1))
    heading, selection = pages[page] if pages else ("Характеристики", [])
    values = [(control_stat_label(stat) or stat["name"], stat["stat_type_id"]) for stat in selection]
    if page:
        values.append(("← Назад", {"stat_page": page - 1}))
    if page + 1 < len(pages):
        values.append(("Дальше →", {"stat_page": page + 1}))
    values.append(("Ввести название", {"stat_name": True}))
    await choose_state(
        message,
        services,
        telegram_id,
        "effect_value",
        data,
        "Выберите характеристику персонажа.",
        values,
        previous,
        title=f"{heading} · {page + 1}/{len(pages)}" if len(pages) > 1 else heading,
    )


def _technique_fields(effect):
    """Ask only the fields relevant to the chosen technique operation."""
    fields = ["action", "technique_kind"]
    fields.append("social_technique_id" if effect.get("technique_kind") == "social" else "combat_technique_id")
    if effect.get("action") == "progress":
        fields.append("training_posts_delta")
    elif effect.get("action") == "grant":
        fields.append("learning_status")
        if effect.get("technique_kind") == "combat":
            fields.append("initial_training_posts")
    return fields


async def _choice_effect_kind(message, services, telegram_id, state, value):
    """Start the form for the selected effect kind."""
    data = deepcopy(state.payload)
    if value == "batch":
        await open_batch(message, services, telegram_id, data, state)
    elif value == "undo":
        data["effects"] = data.get("effects", [])[:-1]
        await effect_menu(message, services, telegram_id, data, state)
    elif value == "done":
        if data.get("mode") in {"proposal", "post"}:
            await show_change_summary(message, services, telegram_id, data, state)
            return
        if data["mode"] == "review":
            await services.moderation.save_review_draft(
                telegram_id=telegram_id,
                request_id=data["request_id"],
                effects=data["effects"],
                expected_version=data["version"],
            )
            await services.conversations.clear(telegram_id=telegram_id)
            await review_card(message, services, telegram_id, data["request_id"])
        else:
            changes = await services.workflow.preview_effects(telegram_id=telegram_id, effects=data["effects"])
            state = await state_set(services, telegram_id, "adjust_reason", data, state)
            await say(
                message,
                message_card(
                    copy_text("form_batch_changes._compile.text_08"),
                    await describe_effect_changes(services, telegram_id, changes)
                    + copy_text("form_effects._choice_effect_kind.text_02"),
                ),
                review_input_controls(state),
            )
    else:
        await effect_question(
            message,
            services,
            telegram_id,
            {**data, "effect": {"kind": value, "character_id": data["character_id"]}},
            state,
        )


async def _choice_effect_value(message, services, telegram_id, state, value):
    """Advance a selected effect field through validation or confirmation."""
    data = deepcopy(state.payload)
    field = data["field"]
    if isinstance(value, dict):
        if field == "stat_type_id" and "stat_page" in value:
            await _stat_picker(message, services, telegram_id, data, state, page=value["stat_page"])
            return
        if field == "stat_type_id" and value.get("stat_name"):
            previous = await state_set(services, telegram_id, "effect_text", data, state)
            await say(
                message,
                message_card("Характеристика", "Введите точное название характеристики."),
                review_input_controls(previous),
            )
            return
        if field == "character_class_id":
            data["effect"]["class_id"] = value["class_id"]
        value = value[field]
    data["effect"][field] = value
    await effect_question(message, services, telegram_id, data, state)


async def _choice_adjust_confirm(message, services, telegram_id, state, value):
    """Submit the confirmed adjustment against the current actor and character."""
    if value is not True:
        await choose_change_summary(message, services, telegram_id, state, value)
        return
    data = deepcopy(state.payload)
    consume_draft = data.get("mode") == "proposal" and not in_workspace()
    if data.get("mode") == "proposal":
        try:
            request = await services.dossier_changes.submit_change(
                telegram_id=telegram_id,
                character_id=data["character_id"],
                effects=data["effects"],
                reason=data["description"],
                basis_post_id=data.get("basis_post_id"),
                basis_url=data.get("basis_url"),
                submission_key=f"telegram:{state.draft_id}",
                recipient_user_ids=data.get("recipient_user_ids"),
                **({"expected_projection": data["projection"]} if "projection" in data else {}),
                **({"telegram_draft": (state.draft_id, state.revision)} if consume_draft else {}),
            )
        except ConflictError:
            if "projection" not in data:
                raise
            await show_change_summary(message, services, telegram_id, data, state, refreshed=True)
            return
    elif data.get("mode") == "target":
        await submit_target(message, services, telegram_id, state)
        return
    elif data.get("mode") == "post":
        request = await services.posts.submit_post(
            telegram_id=telegram_id,
            character_id=data["character_id"],
            url=post_links(data),
            post_type=data["post_type"],
            requested_changes=data["effects"],
            comment=data["description"],
            submission_key=f"telegram:{state.draft_id}",
            recipient_user_ids=data.get("recipient_user_ids"),
        )
    else:
        request = await services.workflow.submit_adjustment(
            telegram_id=telegram_id,
            character_id=data["character_id"],
            effects=data["effects"],
            description=data["description"],
            submission_key=f"telegram:{state.draft_id}",
            recipient_user_ids=data.get("recipient_user_ids"),
        )
    if data.get("mode") == "post":
        await finish_post_draft(services, telegram_id, state)
    elif not consume_draft:
        await services.conversations.clear(telegram_id=telegram_id, previous=state)
    await request_card(message, services, telegram_id, request.request_id)


async def _message_effect_text(message, services, telegram_id, state, text):
    """Process a typed value for the pending effect field."""
    data = deepcopy(state.payload)
    field = data["field"]
    if field == "stat_type_id":
        entries = await services.catalogs.resolve_reference(
            telegram_id=telegram_id, kind="stat", reference=text.strip()
        )
        if len(entries) != 1:
            raise ApplicationValidationError("Характеристика не найдена однозначно. Проверьте название.")
        value = entries[0]["stat_type_id"]
    else:
        value = typed_value(field, text)
    data["effect"][field] = value
    await effect_question(message, services, telegram_id, data, state)


async def _message_adjust_reason(message, services, telegram_id, state, text):
    """Store the justification for a proposed adjustment and show its preview."""
    data = deepcopy(state.payload)
    if data.get("summary"):
        if not text.strip() or len(text.strip()) > 10000:
            raise ApplicationValidationError(
                copy_text("workflow.dossier_changes.DossierChangeService.submit_change.text_01")
            )
        await show_change_summary(message, services, telegram_id, {**data, "description": text.strip()}, state)
        return
    if data.get("mode") == "proposal":
        if data.get("basis_post_id") is not None:
            await _change_confirmation(message, services, telegram_id, {**data, "description": text}, state)
            return
        await choose_state(
            message,
            services,
            telegram_id,
            "change_basis",
            {**data, "description": text},
            copy_text("form_effects._message_adjust_reason.text_01"),
            [
                (copy_text("form_effects._message_adjust_reason.text_02"), "none"),
                (copy_text("form_effects._message_adjust_reason.text_03"), "existing"),
                (copy_text("form_effects._message_adjust_reason.text_04"), "url"),
            ],
            state,
            title=copy_text("form_effects._message_adjust_reason.text_05"),
        )
        return
    await _change_confirmation(message, services, telegram_id, {**data, "description": text}, state)


async def _change_confirmation(message, services, telegram_id, data, previous):
    """Keep requested changes and their optional basis reviewable before submission."""
    if data.get("summary"):
        await show_change_summary(message, services, telegram_id, data, previous)
        return
    await choose_state(
        message,
        services,
        telegram_id,
        "adjust_confirm",
        data,
        copy_text("form_effects._change_confirmation.text_01")
        + await describe_effects(services, telegram_id, data["effects"])
        + copy_text("form_effects._change_confirmation.text_02")
        + data["description"]
        + (copy_text("form_effects._change_confirmation.text_03") + data["basis_url"] if data.get("basis_url") else ""),
        [(copy_text("form_effects._change_confirmation.text_04"), True)],
        previous,
        title=copy_text("form_effects._change_confirmation.text_05"),
    )


async def choose_change_basis(message, services, telegram_id, state, value):
    """Use the selected basis to continue the dossier-change form."""
    data = deepcopy(state.payload)
    if value == "summary":
        await show_change_summary(message, services, telegram_id, data, state)
    elif value == "url":
        updated = await state_set(services, telegram_id, "change_basis_url", data, state)
        await say(
            message,
            message_card(
                copy_text("form_effects.choose_change_basis.text_01"),
                copy_text("form_effects.choose_change_basis.text_02"),
            ),
            (
                [[(copy_text("changes.summary.back"), f"sw:changesummary:{updated.draft_id}:{updated.revision}")]]
                if data.get("summary")
                else []
            )
            + review_input_controls(updated),
        )
    elif value == "existing" or isinstance(value, dict) and "offset" in value:
        offset = value.get("offset", 0) if isinstance(value, dict) else 0
        posts = await services.posts.list_character_posts(
            telegram_id=telegram_id, character_id=data["character_id"], limit=10, offset=offset
        )
        options = [(post["url"][-70:], {"post_id": post["post_id"]}) for post in posts]
        if len(posts) == 10:
            options.append((copy_text("dossier_pages.dossier_page.text_02"), {"offset": offset + 10}))
        options.append(
            (copy_text("changes.summary.back"), "summary")
            if data.get("summary")
            else (copy_text("form_effects._message_adjust_reason.text_02"), "none")
        )
        await choose_state(
            message,
            services,
            telegram_id,
            "change_basis",
            data,
            (
                copy_text("form_effects.choose_change_basis.text_05")
                if posts
                else copy_text("form_effects.choose_change_basis.text_06")
            ),
            options,
            state,
            title=copy_text("form_effects.choose_change_basis.text_07"),
        )
    else:
        data.pop("basis_post_id", None)
        data.pop("basis_url", None)
        if isinstance(value, dict) and value.get("post_id"):
            post = await services.posts.get_post(telegram_id=telegram_id, post_id=value["post_id"])
            data.update(basis_post_id=post["post_id"], basis_url=post["url"])
        await _change_confirmation(message, services, telegram_id, data, state)


async def message_change_basis_url(message, services, telegram_id, state, text):
    """Validate the post link entered as the basis for a dossier change."""
    data = {**state.payload, "basis_url": normalize_post_url(text), "basis_post_id": None}
    await _change_confirmation(message, services, telegram_id, data, state)


async def handle_effect_callback(message, services, telegram_id, action, parts):
    """Route effect menu and adjustment callbacks."""
    if action == "changesummary" and len(parts) == 2:
        await summary_back(message, services, telegram_id, parts)
        return True
    if action == "reffects" and len(parts) == 1:
        card = await services.moderation.get_review_card(telegram_id=telegram_id, request_id=number(parts[0]))
        character_id = card.request.subject_character_id
        if character_id is None:
            await say(
                message,
                message_card(
                    copy_text("form_effects.handle_effect_callback.text_01"),
                    copy_text("form_effects.handle_effect_callback.text_02"),
                ),
                [[(copy_text("form_effects.handle_effect_callback.text_03"), f"sw:review:{card.request.request_id}")]],
            )
        else:
            await effect_menu(
                message,
                services,
                telegram_id,
                {
                    "request_id": card.request.request_id,
                    "version": card.version,
                    "character_id": character_id,
                    "effects": list(card.effects),
                    "mode": "review",
                },
            )
    else:
        return False
    return True
