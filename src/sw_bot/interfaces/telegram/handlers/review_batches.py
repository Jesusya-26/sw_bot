"""Select, preview, and atomically save the same correction across review records."""

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.interfaces.telegram.controls import number
from sw_bot.interfaces.telegram.controls import send as say
from sw_bot.interfaces.telegram.controls import version_number
from sw_bot.interfaces.telegram.display_names import normalize_name
from sw_bot.interfaces.telegram.editor.fields import choices_for, converted_text
from sw_bot.interfaces.telegram.review_checks import issue_parts
from sw_bot.interfaces.telegram.review_editor import issue_fingerprint
from sw_bot.interfaces.telegram.review_groups import field_value, issue_groups, path_subject
from sw_bot.interfaces.telegram.style import card
from sw_bot.messages import text as copy_text
from sw_bot.modules.dossiers.contracts import DossierSnapshot
from sw_bot.modules.dossiers.editing import set_field
from sw_bot.modules.dossiers.sealing_editing import set_sealing_operations

from .form_common import choose_state, finish_review_input, review_input_controls, state_set
from .review_reference_views import references

PAGE_SIZE = 6


async def show_issue_groups(message, services, telegram_id, request_id, page=0):
    """Start from repeated validation rules rather than a long list of fields."""
    preview = await services.moderation.get_review_card(telegram_id=telegram_id, request_id=request_id)
    groups = issue_groups(preview.snapshot, preview.issues)
    _require_page(page, len(groups))
    rows = []
    for index, group in enumerate(groups[page * PAGE_SIZE : (page + 1) * PAGE_SIZE], page * PAGE_SIZE):
        callback = f"sw:rbgroup:{request_id}:{preview.version}:{index}:{group.fingerprint}:0"
        rows.append([(f"{group.title} · {len(group.indices)}"[:60], callback)])
    navigation = _pages(page, len(groups), f"sw:rchecks:{request_id}:")
    if navigation:
        rows.append(navigation)
    rows.append([(copy_text("form_effects.handle_effect_callback.text_03"), f"sw:review:{request_id}")])
    text = (
        copy_text("review_batches.show_issue_groups.text_02", value=len(preview.issues), value_2=len(groups))
        if groups
        else copy_text("review_checks.render_checks_page.text_03")
    )
    await say(message, card(copy_text("review_batches.show_issue_groups.text_04", request_id=request_id), text), rows)


async def _current(services, telegram_id, data):
    """Reload the review state and ensure the persisted selection is current."""
    preview = await services.moderation.get_review_card(telegram_id=telegram_id, request_id=data["request_id"])
    groups = issue_groups(preview.snapshot, preview.issues)
    index = data["group_index"]
    if (
        preview.request.status != "pending"
        or preview.version != data["version"]
        or index >= len(groups)
        or groups[index].fingerprint != data["fingerprint"]
    ):
        raise ConflictError(copy_text("form_review.fix_review_issue.text_01"))
    return preview, groups[index]


async def open_issue_group(message, services, telegram_id, parts):
    """Bind a group to both the current draft revision and its exact validation rules."""
    data = dict(
        zip(
            ("request_id", "version", "group_index"),
            (number(parts[0]), version_number(parts[1]), version_number(parts[2])),
        )
    )
    data.update(fingerprint=parts[3], page=version_number(parts[4]))
    preview, group = await _current(services, telegram_id, data)
    if group.catalog:
        await references(message, services, telegram_id, data["request_id"])
        return
    page = data["page"]
    _require_page(page, len(group.indices))
    indices = group.indices[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]
    lines, rows = _group_details(preview, data, indices)
    if group.batchable:
        rows.insert(
            0,
            [
                (
                    copy_text("review_batches.open_issue_group.text_01", value=len(group.paths)),
                    f"sw:rbstart:{data['request_id']}:{preview.version}:{data['group_index']}:{group.fingerprint}",
                )
            ],
        )
    prefix = f"sw:rbgroup:{data['request_id']}:{preview.version}:{data['group_index']}:{group.fingerprint}:"
    navigation = _pages(page, len(group.indices), prefix)
    if navigation:
        rows.append(navigation)
    rows.append([(copy_text("review_batches.open_issue_group.text_02"), f"sw:rchecks:{data['request_id']}:0")])
    rows.append([(copy_text("form_effects.handle_effect_callback.text_03"), f"sw:review:{data['request_id']}")])
    await say(message, card(f"{group.title} · {len(group.indices)}", "\n\n".join(lines)), rows)


def _group_details(preview, data, indices):
    """Render one short page of concrete records and their individual corrections."""
    lines, rows = [], []
    for index in indices:
        issue = preview.issues[index]
        path, explanation = issue_parts(issue)
        subject = normalize_name(path_subject(preview.snapshot, path))
        lines.append(f"• {subject[:180]}\n{explanation}")
        rows.append(
            [
                (
                    f"Исправить: {subject}"[:60],
                    f"sw:rfix:{data['request_id']}:{preview.version}:{index}:{issue_fingerprint(issue)}",
                )
            ]
        )
    return lines, rows


async def start_batch(message, services, telegram_id, parts):
    """Require an explicit record selection before offering a shared value."""
    data = {
        "request_id": number(parts[0]),
        "version": version_number(parts[1]),
        "group_index": version_number(parts[2]),
        "fingerprint": parts[3],
        "selected_paths": [],
        "page": 0,
    }
    await _selection(message, services, telegram_id, data)


async def _selection(message, services, telegram_id, data, previous=None):
    """Display the unresolved reference occurrences available for grouped review."""
    preview, group = await _current(services, telegram_id, data)
    if not group.batchable:
        raise ApplicationValidationError(copy_text("review_batches._selection.text_01"))
    page = data.get("page", 0)
    _require_page(page, len(group.paths))
    selected = set(data["selected_paths"])
    values = [
        (
            (
                (copy_text("icons.extra_32") if path in selected else copy_text("icons.extra_33"))
                + f" {normalize_name(path_subject(preview.snapshot, path))}"
            )[:60],
            {"toggle": path},
        )
        for path in group.paths[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]
    ]
    if page:
        values.append((copy_text("form_catalog_admin.show_entries.text_01"), {"page": page - 1}))
    if (page + 1) * PAGE_SIZE < len(group.paths):
        values.append((copy_text("form_catalog_admin.show_entries.text_02"), {"page": page + 1}))
    values += [
        (copy_text("review_batches._selection.text_04"), {"all": True}),
        (copy_text("review_batches._selection.text_05"), {"clear": True}),
        (copy_text("review_batches._selection.text_06"), {"input": True}),
    ]
    await choose_state(
        message,
        services,
        telegram_id,
        "review_batch_select",
        data,
        copy_text(
            "review_batches._selection.text_07", title=group.title, value=len(selected), value_2=len(group.paths)
        ),
        values,
        previous,
        title=copy_text("review_batches._selection.text_08"),
    )


def _common_choices(snapshot, paths):
    """Find catalog matches that can be applied to the selected occurrences."""
    first = choices_for(snapshot, paths[0])
    allowed = [set(value for _, value in choices_for(snapshot, path)) for path in paths[1:]]
    return [(label, value) for label, value in first if all(value in values for values in allowed)]


async def choose_batch_selection(message, services, telegram_id, state, value):
    """Recheck current blockers on every persisted selection, including pagination."""
    data = {**state.payload}
    preview, group = await _current(services, telegram_id, data)
    selected = set(data["selected_paths"])
    if "toggle" in value:
        path = value["toggle"]
        if path not in group.paths:
            raise ConflictError(copy_text("review_batches.choose_batch_selection.text_01"))
        selected.symmetric_difference_update({path})
    elif value.get("all"):
        selected = set(group.paths)
    elif value.get("clear"):
        selected.clear()
    elif "page" in value:
        data["page"] = value["page"]
    data["selected_paths"] = [path for path in group.paths if path in selected]
    if not value.get("input"):
        await _selection(message, services, telegram_id, data, state)
        return
    if not selected:
        raise ApplicationValidationError(copy_text("review_batches.choose_batch_selection.text_02"))
    choices = _common_choices(DossierSnapshot.from_dict(preview.snapshot), data["selected_paths"])
    prompt = copy_text("review_batches.choose_batch_selection.text_03", title=group.title, value=len(selected))
    if group.correction_mode == "sealing_operation":
        choices = []
        prompt = copy_text("review_batches.choose_batch_selection.text_04")
    if choices:
        await choose_state(
            message,
            services,
            telegram_id,
            "review_batch_value",
            data,
            prompt,
            choices,
            state,
            title=copy_text("review_batches.choose_batch_selection.text_05"),
        )
    else:
        changed = await state_set(services, telegram_id, "review_batch_text", data, state)
        await say(
            message,
            card(
                copy_text("review_batches.choose_batch_selection.text_05"),
                prompt + copy_text("review_batches.choose_batch_selection.text_07"),
            ),
            review_input_controls(changed),
        )


def _proposed(snapshot, paths, value, mode="field"):
    """Construct the grouped proposal for a new catalog entry."""
    changed = DossierSnapshot.from_dict(snapshot)
    if mode == "sealing_operation":
        return set_sealing_operations(changed, paths, value).to_dict()
    for path in paths:
        text = converted_text(changed, path, value, choices_for(changed, path))
        changed = set_field(changed, path, text)
    return changed.to_dict()


async def batch_value(message, services, telegram_id, state, value):
    """Validate the complete proposed change before displaying its confirmation."""
    data = {**state.payload, "value": value, "page": 0}
    preview, group = await _current(services, telegram_id, data)
    _selected(data, group)
    try:
        _proposed(preview.snapshot, data["selected_paths"], value, group.correction_mode)
    except ValueError as exc:
        raise ApplicationValidationError(str(exc)) from exc
    await _confirmation(message, services, telegram_id, data, state)


def _selected(data, group):
    """Collect the reference occurrences selected for the grouped decision."""
    paths = data["selected_paths"]
    if not paths or len(set(paths)) != len(paths) or not set(paths) <= set(group.paths) or not group.batchable:
        raise ConflictError(copy_text("review_batches._selected.text_01"))


def _brief(value, units=100):
    """Reserve a bounded UTF-16 excerpt for every record on a single Telegram page."""
    text = str(value)
    encoded = text.encode("utf-16-le")
    return text if len(encoded) <= units * 2 else encoded[: (units - 1) * 2].decode("utf-16-le", errors="ignore") + "…"


async def _confirmation(message, services, telegram_id, data, previous):
    """Display the grouped catalog change before it is saved to the review draft."""
    preview, group = await _current(services, telegram_id, data)
    _selected(data, group)
    changed = _proposed(preview.snapshot, data["selected_paths"], data["value"], group.correction_mode)
    page, paths = data.get("page", 0), data["selected_paths"]
    _require_page(page, len(paths))
    typed = DossierSnapshot.from_dict(changed)
    lines = [
        copy_text("review_batches._confirmation.text_01", title=group.title, value=len(paths)),
        copy_text("review_batches._confirmation.text_02"),
    ]
    if group.correction_mode == "sealing_operation":
        lines.append(copy_text("review_batches._confirmation.text_03"))
    before_snapshot = DossierSnapshot.from_dict(preview.snapshot).to_dict()
    for path in paths[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]:
        lines.extend(_change_excerpt(before_snapshot, changed, typed, path, group.correction_mode))
    values = [
        (copy_text("review_batches._confirmation.text_04", value=len(paths)), {"apply": True}),
        (copy_text("review_batches._confirmation.text_05"), {"select": True}),
    ]
    if page:
        values.append((copy_text("review_batches._confirmation.text_06"), {"page": page - 1}))
    if (page + 1) * PAGE_SIZE < len(paths):
        values.append((copy_text("review_batches._confirmation.text_07"), {"page": page + 1}))
    await choose_state(
        message,
        services,
        telegram_id,
        "review_batch_preview",
        data,
        "\n".join(lines),
        values,
        previous,
        title=copy_text("review_batches._confirmation.text_08"),
    )


def _change_excerpt(snapshot, changed, typed, path, mode):
    """Show the exact old and new provenance, including older persisted contracts."""
    lines = []
    before, after = field_value(snapshot, path), field_value(changed, path)
    labels = dict((value, label) for label, value in choices_for(typed, path))
    if mode == "sealing_operation":
        before = _operation_name(before)
        after = _operation_name(after)
    before = labels.get(str(before), before) if before is not None else copy_text("dossier_view._text.text_01")
    after = labels.get(str(after), after) if after is not None else copy_text("dossier_view._text.text_01")
    lines.append(
        f"\n• {_brief(normalize_name(path_subject(snapshot, path)))}\n{_brief(before, 70)} → {_brief(after, 70)}"
    )
    return lines


def _operation_name(reference):
    """Read the shared sealing operation entered for a grouped correction."""
    return f"{reference.get('name') or 'не указано'} [{reference.get('rank') or '?'}]" if reference else None


async def choose_batch_preview(message, services, telegram_id, state, value):
    """Save exactly one canonical snapshot after a final permission and version check."""
    data = {**state.payload}
    preview, group = await _current(services, telegram_id, data)
    _selected(data, group)
    if value.get("select"):
        data["page"] = 0
        await _selection(message, services, telegram_id, data, state)
    elif "page" in value:
        data["page"] = value["page"]
        await _confirmation(message, services, telegram_id, data, state)
    elif value.get("apply"):
        snapshot = _proposed(preview.snapshot, data["selected_paths"], data["value"], group.correction_mode)
        await services.moderation.save_review_draft(
            telegram_id=telegram_id, request_id=data["request_id"], snapshot=snapshot, expected_version=data["version"]
        )
        await finish_review_input(services, telegram_id)
        await show_issue_groups(message, services, telegram_id, data["request_id"])


def _require_page(page, count):
    """Reject a page outside the current batch selection."""
    if page < 0 or (page and page * PAGE_SIZE >= count):
        raise ApplicationValidationError(copy_text("review_batches._require_page.text_01"))


def _pages(page, count, prefix):
    """Build the applicable page navigation buttons for a batch screen."""
    return ([(copy_text("dossier_pages.dossier_page.text_01"), f"{prefix}{page - 1}")] if page else []) + (
        [(copy_text("dossier_pages.dossier_page.text_02"), f"{prefix}{page + 1}")]
        if (page + 1) * PAGE_SIZE < count
        else []
    )
