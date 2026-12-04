"""Section-first navigation for typed, revision-bound review corrections."""

import re
from copy import deepcopy

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.interfaces.telegram.controls import send as say
from sw_bot.interfaces.telegram.display_names import normalize_name
from sw_bot.interfaces.telegram.dossier_view import DOSSIER_CATEGORIES
from sw_bot.interfaces.telegram.editor.fields import reference_choices_for
from sw_bot.interfaces.telegram.review_editor import (
    EDITOR_PAGE_SIZE,
    EditorEntry,
    editor_entries,
    entry_fields,
    field_groups,
    field_label,
)
from sw_bot.interfaces.telegram.style import card
from sw_bot.messages import text as copy_text
from sw_bot.modules.dossiers.contracts import DossierSnapshot
from sw_bot.modules.dossiers.editing import INVENTORY_EXTENSIONS, inventory_extension_choices
from sw_bot.modules.dossiers.sealing_editing import set_sealing_operations

from .form_common import choose_state, finish_review_input, review_input_controls, state_set


async def _preview(services, telegram_id, data):
    """Load the review only if its decision remains pending at the expected revision."""
    preview = await services.moderation.get_review_card(telegram_id=telegram_id, request_id=data["request_id"])
    if preview.request.status != "pending" or preview.version != data["version"]:
        raise ConflictError(copy_text("form_review._message_reject_reason.text_01"))
    return preview


def _page(values, page):
    """Slice a review menu and add navigation within its current choice list."""
    if page < 0 or (page and page * EDITOR_PAGE_SIZE >= len(values)):
        raise ApplicationValidationError(copy_text("review_editing._page.text_01"))
    start = page * EDITOR_PAGE_SIZE
    result = values[start : start + EDITOR_PAGE_SIZE]
    if page:
        result.append((copy_text("dossier_pages.dossier_page.text_01"), {"page": page - 1}))
    if start + EDITOR_PAGE_SIZE < len(values):
        result.append((copy_text("dossier_pages.dossier_page.text_02"), {"page": page + 1}))
    return result


async def show_editor(message, services, telegram_id, data, previous=None):
    """Render one bounded menu, never the complete recursive field whitelist."""
    preview = await _preview(services, telegram_id, data)
    data = {**data, "snapshot": preview.snapshot}
    category, prefix = (data.get(key) for key in ("category", "entry"))
    page = data.get("page", 0)
    if category is None:
        values = [(label, {"category": key}) for key, label in DOSSIER_CATEGORIES.items()]
        title, prompt = copy_text("dialog.DossierEditor.show_fields.text_05"), copy_text(
            "review_editing.show_editor.text_02"
        )
    elif prefix is None:
        entries = editor_entries(preview.snapshot, category, preview.issues)
        values = [(entry.label, {"entry": entry.prefix}) for entry in entries]
        values = _page(values, page) + [(copy_text("review_editing.show_editor.text_03"), {"category": None})]
        title, prompt = DOSSIER_CATEGORIES[category], (
            copy_text("review_editing.show_editor.text_04")
            if entries
            else copy_text("review_editing.show_editor.text_05")
        )
    else:
        entry = next(
            (row for row in editor_entries(preview.snapshot, category, preview.issues) if row.prefix == prefix), None
        )
        if entry is None:
            raise ApplicationValidationError(copy_text("review_editing.show_editor.text_06"))
        if entry.prefix.startswith("stats."):
            await edit_stat(message, services, telegram_id, data, entry, previous)
            return
        values = _entry_menu(data, preview, entry)
        title, prompt = entry.label, copy_text("review_editing.show_editor.text_07")
    await choose_state(message, services, telegram_id, "review_editor", data, prompt, values, previous, title=title)


def _entry_menu(data, preview, entry):
    """Build grouped field choices for a single dossier entry."""
    groups = field_groups(preview.snapshot, entry, preview.issues)
    group, page = data.get("group"), data.get("page", 0)
    if group is not None:
        if group not in groups:
            raise ApplicationValidationError(copy_text("review_editing._entry_menu.text_01"))
        if group == "Модификации":
            return _modification_menu(data, preview.snapshot, entry, groups[group])
        values = [(field_label(field, entry), {"field": field.path}) for field in groups[group]]
        return _page(values, page) + [(copy_text("review_editing._entry_menu.text_02"), {"group": None})]
    if len(groups) == 1:
        fields = next(iter(groups.values()))
        values = [(field_label(field, entry), {"field": field.path}) for field in fields]
    else:
        required = groups.pop("Требует исправления", [])
        values = [(f"⚠ {field_label(field, entry)}", {"field": field.path}) for field in required]
        values += [(label, {"group": label}) for label in groups]
    return _page(values, page) + [(copy_text("review_editing._entry_menu.text_03"), {"entry": None})]


def _modification_menu(data, snapshot, entry, fields):
    """List an item's modifications or the fields of one selected modification."""
    index = data.get("modification")
    modifications = snapshot["inventory"][int(entry.prefix.split(".")[1])]["modifications"]
    if index is None:
        values = [
            (normalize_name(row["name"]), {"modification": position}) for position, row in enumerate(modifications)
        ]
        back = (copy_text("review_editing._entry_menu.text_02"), {"group": None})
    else:
        if not isinstance(index, int) or not 0 <= index < len(modifications):
            raise ApplicationValidationError(copy_text("review_editing._modification_menu.text_02"))
        prefix = f"{entry.prefix}.modifications.{index}."
        values = [
            (field_label(field, entry), {"field": field.path}) for field in fields if field.path.startswith(prefix)
        ]
        back = (copy_text("review_editing._modification_menu.text_03"), {"modification": None})
    return _page(values, data.get("page", 0)) + [back]


async def choose_editor(message, services, telegram_id, state, value):
    """Recheck review access and revision before following a persisted menu choice."""
    data = dict(state.payload)
    if "field" in value:
        preview = await _preview(services, telegram_id, data)
        data["snapshot"] = preview.snapshot
        entry = next(
            (
                row
                for row in editor_entries(preview.snapshot, data["category"], preview.issues)
                if row.prefix == data["entry"]
            ),
            None,
        )
        if entry is None or value["field"] not in {field.path for field in entry_fields(preview.snapshot, entry)}:
            raise ConflictError(copy_text("review_editing.choose_editor.text_01"))
        await edit_field(message, services, telegram_id, data, value["field"], state, title=entry.label)
        return
    for key in ("category", "entry", "group", "modification", "page"):
        if key in value:
            data[key] = value[key]
            if key == "category":
                data.pop("entry", None)
                data.pop("group", None)
                data.pop("modification", None)
            elif key == "entry":
                data.pop("group", None)
                data.pop("modification", None)
            elif key == "group":
                data.pop("modification", None)
            if key != "page":
                data["page"] = 0
    await show_editor(message, services, telegram_id, data, state)


async def edit_field(
    message,
    services,
    telegram_id,
    data,
    field,
    previous=None,
    *,
    title=copy_text("form_review._choice_review_field.text_01"),
):
    """Open the existing typed input contract for one selected, whitelisted field."""
    # The current review snapshot and conversation revision remain explicit inputs.
    # pylint: disable=too-many-arguments,too-many-positional-arguments
    snapshot = DossierSnapshot.from_dict(data["snapshot"])
    fields = {row.path: row for row in entry_fields(snapshot.to_dict(), _field_entry(field))}
    if field not in fields:
        raise ApplicationValidationError(copy_text("dialog.DossierEditor.extensions.text_14"))
    label = fields[field].label.split(" · ")[-1]
    choices = await reference_choices_for(services, telegram_id, snapshot, field)
    prompt = copy_text("review_editing.edit_field.text_03", label=label)
    if field.endswith(".sealed_technique.is_artisan_prepared"):
        prompt = copy_text("artisan_seal.prompt")
    if choices:
        await choose_state(
            message,
            services,
            telegram_id,
            "review_field_value",
            {**data, "field": field},
            prompt,
            choices + [(copy_text("review_editing.edit_field.text_04"), "—")],
            previous,
            title=title,
        )
    else:
        state = await state_set(
            services, telegram_id, "review_text", {**data, "field": field}, previous, prompt=prompt, title=title
        )
        await say(message, card(title, prompt), review_input_controls(state))


async def edit_stat(message, services, telegram_id, data, entry, previous=None):
    """Edit the three nullable stat components as one atomic form submission."""
    # The persisted entry prefix and conversation revision bind the combined input.
    # pylint: disable=too-many-arguments,too-many-positional-arguments
    stat = data["snapshot"]["stats"][int(entry.prefix.split(".")[1])]
    lines = [
        f"{label}: {stat.get(key) if stat.get(key) is not None else 'не указано'}"
        for key, label in (
            ("base", copy_text("display_values.text_23")),
            ("bonus", copy_text("display_values.text_24")),
            ("temporary", copy_text("review_editing.edit_stat.text_03")),
        )
    ]
    prompt = "\n".join(lines) + (copy_text("review_editing.edit_stat.text_04"))
    state = await state_set(
        services,
        telegram_id,
        "review_stat",
        {**data, "stat_prefix": entry.prefix},
        previous,
        prompt=prompt,
        title=entry.label,
    )
    await say(
        message,
        card(entry.label, prompt),
        [
            [
                (
                    copy_text("review_editing.edit_stat.text_05"),
                    f"sw:rstatcode:{data['request_id']}:{data['version']}:{entry.prefix.split('.')[1]}",
                )
            ]
        ]
        + review_input_controls(state),
    )


async def offer_missing_extension(message, services, telegram_id, data, path):
    """Offer one explicit initialization when a blocker targets an absent optional object."""
    parts = path.split(".")
    if len(parts) < 3 or parts[0] != "inventory" or not parts[1].isdigit():
        return False
    item_index = int(parts[1])
    relative = ".".join(parts[2:])
    item = data["snapshot"]["inventory"][item_index]
    if relative == "sealed_technique.sealing_technique" and item.get("sealed_technique"):
        await _start_sealing_operation(message, services, telegram_id, {**data, "item_index": item_index})
        return True
    matching = [
        (label, {"index": index, "enabled": True})
        for label, index, enabled in inventory_extension_choices(item)
        if enabled and INVENTORY_EXTENSIONS[index][0] == relative
    ]
    if not matching:
        return False
    await choose_state(
        message,
        services,
        telegram_id,
        "review_extension",
        {**data, "item_index": item_index},
        copy_text("review_editing.offer_missing_extension.text_01"),
        matching,
        title=normalize_name(item["name"]),
    )
    return True


async def _start_sealing_operation(message, services, telegram_id, data, previous=None):
    """Ask for the separate technique used to create an existing seal."""
    state = await state_set(services, telegram_id, "review_sealing_operation", data, previous)
    await say(
        message,
        card(
            copy_text("review_groups._make_group.text_03"),
            copy_text("review_editing._start_sealing_operation.text_02"),
        ),
        review_input_controls(state),
    )


async def _message_sealing_operation(message, services, telegram_id, state, text):
    """Preview a named operation without inventing it or changing the carrier talent."""
    await choose_item_resolution(message, services, telegram_id, state, {"operation_value": text})


async def offer_technique_conflict(message, services, telegram_id, data, path):
    """Ask which incompatible item effect is correct without deleting either implicitly."""
    parts = path.split(".")
    if len(parts) < 3 or parts[0] != "inventory" or not parts[1].isdigit():
        return False
    item_index = int(parts[1])
    item = data["snapshot"]["inventory"][item_index]
    if item.get("sealed_technique") is None or not any(
        m["modification_type"] == "craft" for m in item["modifications"]
    ):
        return False
    await choose_state(
        message,
        services,
        telegram_id,
        "review_item_resolution",
        {**data, "item_index": item_index},
        copy_text("review_editing.offer_technique_conflict.text_01"),
        [
            (copy_text("review_editing.offer_technique_conflict.text_02"), {"keep": "craft"}),
            (copy_text("review_editing.offer_technique_conflict.text_03"), {"keep": "sealed"}),
        ],
        title=normalize_name(item["name"]),
    )
    return True


async def choose_item_resolution(message, services, telegram_id, state, value):
    """Preview a concrete item correction, keeping the submitted source unchanged."""
    data = deepcopy(state.payload)
    await _preview(services, telegram_id, data)
    if value.get("operation"):
        await _start_sealing_operation(message, services, telegram_id, data, state)
        return
    action = data.get("resolution") if value.get("confirm") else value
    item = data["snapshot"]["inventory"][data["item_index"]]
    if action.get("talent"):
        raise ConflictError(copy_text("review_editing.choose_item_resolution.text_01"))
    if action.get("operation_value"):
        path = f"inventory.{data['item_index']}.sealed_technique.sealing_technique"
        try:
            data["snapshot"] = set_sealing_operations(
                DossierSnapshot.from_dict(data["snapshot"]), [path], action["operation_value"]
            ).to_dict()
        except ValueError as exc:
            raise ApplicationValidationError(str(exc)) from exc
        item = data["snapshot"]["inventory"][data["item_index"]]
        operation = item["sealed_technique"]["sealing_technique"]
        description = copy_text(
            "review_editing.choose_item_resolution.text_02", name=operation["name"], rank=operation["rank"]
        )
    elif action.get("keep") == "craft":
        technique = item["sealed_technique"]["technique"]
        name = (technique.get("name") or "").strip().casefold()
        item["modifications"] = [
            m
            for m in item["modifications"]
            if not (
                m["modification_type"] == "seal"
                and re.sub(r"\s*\[[EDCBASЕДСВБА]\]\s*$", "", m["name"], flags=re.I).strip().casefold() == name
            )
        ]
        item["sealed_technique"] = None
        description = copy_text("review_editing.choose_item_resolution.text_03")
    elif action.get("keep") == "sealed":
        item["modifications"] = [m for m in item["modifications"] if m["modification_type"] != "craft"]
        description = copy_text("review_editing.choose_item_resolution.text_04")
    else:
        raise ApplicationValidationError(copy_text("review_editing.choose_item_resolution.text_05"))
    if value.get("confirm"):
        snapshot = DossierSnapshot.from_dict(data["snapshot"]).to_dict()
        await services.moderation.save_review_draft(
            telegram_id=telegram_id, request_id=data["request_id"], snapshot=snapshot, expected_version=data["version"]
        )
        await finish_review_input(services, telegram_id)
        await say(
            message,
            card(
                copy_text("review_editing.choose_item_resolution.text_06"),
                copy_text("review_editing.choose_item_resolution.text_07"),
            ),
            [
                [(copy_text("form_review._review_controls.text_11"), f"sw:rchecks:{data['request_id']}:0")],
                [(copy_text("form_effects.handle_effect_callback.text_03"), f"sw:review:{data['request_id']}")],
            ],
        )
        return
    await choose_state(
        message,
        services,
        telegram_id,
        "review_item_resolution",
        {**state.payload, "resolution": action},
        description + copy_text("review_editing.choose_item_resolution.text_10"),
        [(copy_text("review_editing.choose_item_resolution.text_11"), {"confirm": True})],
        state,
        title=normalize_name(item["name"]),
    )


def _field_entry(field):
    """Identify the owning editor entry from a whitelisted field path."""
    parts = field.split(".")
    prefix = ".".join(parts[:2]) if len(parts) > 1 and parts[1].isdigit() else parts[0]
    return EditorEntry(prefix, copy_text("form_review._field_error.text_03"), "overview")
