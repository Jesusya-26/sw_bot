"""Administrative request review, import corrections, and catalog decisions."""

from copy import deepcopy
from datetime import timezone
from decimal import Decimal
from uuid import uuid4

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.interfaces.telegram.controls import number
from sw_bot.interfaces.telegram.controls import send as say
from sw_bot.interfaces.telegram.controls import version_number
from sw_bot.interfaces.telegram.editor.fields import COLLECTIONS, choices_for, converted_text
from sw_bot.interfaces.telegram.presentation import (
    PROFILE_LABELS,
    VALUE_LABELS,
    render_import_overview,
    request_attribution,
)
from sw_bot.interfaces.telegram.review_checks import (
    issue_parts,
    summarize_checks,
)
from sw_bot.interfaces.telegram.review_editor import entry_for_path, is_catalog_issue, issue_fingerprint
from sw_bot.interfaces.telegram.style import card as message_card
from sw_bot.interfaces.telegram.text import in_workspace, new_messages
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.technique_order import rank_order
from sw_bot.modules.dossiers.contracts import DossierSnapshot
from sw_bot.modules.dossiers.editing import (
    INVENTORY_EXTENSIONS,
    editable_fields,
    inventory_extension_choices,
    require_feature_removable,
    set_field,
    set_inventory_extension,
)
from sw_bot.modules.workflow.contracts import POST_PURPOSES, post_links

from .form_common import (
    LABELS,
    choose_state,
    describe,
    describe_effect_changes,
    describe_effects,
    describe_target_profile,
    finish_review_input,
    review_input_controls,
    state_set,
    typed_value,
)
from .mission_review import mission_review_card
from .navigation import named_profile
from .registration_view import registration_description
from .review_batches import open_issue_group, show_issue_groups, start_batch
from .review_changes import effect_review, review_change_text
from .review_editing import edit_field, edit_stat, offer_missing_extension, offer_technique_conflict, show_editor
from .review_reference_views import reference_matches, references

_PROFILE_REVIEW_FIELDS = (
    "name",
    "village_id",
    "rank_id",
    "clan_id",
    "status",
    "age",
    "height_cm",
    "weight_kg",
    "questionnaire_url",
    "origin_post_urls",
    "biography",
    "notes",
)


async def review_card(message, services, telegram_id, request_id, *, rejection_state=None):
    """Show the proposed decision and revision-bound review controls."""
    card = await services.moderation.get_review_card(telegram_id=telegram_id, request_id=request_id)
    if card.request.request_type == "mission":
        await mission_review_card(message, services, telegram_id, request_id)
        return
    if rejection_state and (card.request.status != "pending" or card.version != rejection_state.payload["version"]):
        await finish_review_input(services, telegram_id)
        rejection_state = None
    review = None
    workspace = in_workspace()
    if card.request.request_type == "manual_adjustment":
        review = await _manual_review(services, telegram_id, card)
    elif card.request.request_type == "character_profile" and "profile" not in card.snapshot:
        review = await _profile_review(services, telegram_id, card)
    text = (
        ""
        if workspace and review is not None
        else await _review_content(services, telegram_id, card, review=review, attribution=not workspace)
    )
    rows = _review_controls(card)
    if rejection_state:
        rows = review_input_controls(rejection_state)[-1:]
    await say(
        message,
        message_card(copy_text("form_review.review_card.text_01", request_id=request_id), text),
        rows,
        workspace_view=_review_workspace(card, review, text, rejecting=bool(rejection_state)) if workspace else None,
    )


async def _manual_review(services, telegram_id, card):
    """Project the request to its subject, source material and changed fields."""
    description = card.request.description or ""
    prefix = "Изменения в разделе «"
    section = description[len(prefix) : -1] if description.startswith(prefix) and description.endswith("»") else ""
    return {
        "section": section,
        "subject": (card.before or {}).get("name", ""),
        "reason": "" if section else description,
        "source": card.snapshot.get("basis_url"),
        "posts": card.snapshot.get("post_urls", []),
        "profile": describe_target_profile(card.snapshot),
        "changes": await effect_review(services, telegram_id, card),
    }


def _profile_value(field, value):
    """Keep number precision stable across submitted and current profiles."""
    if field in {"height_cm", "weight_kg"} and value is not None:
        return format(Decimal(str(value)).normalize(), "f")
    return value


async def _profile_review(services, telegram_id, card):
    """Compare only profile fields named and changed by the proposed update."""
    previous = card.before or {}
    proposed = card.after or {}
    if card.request.status == "rejected" and previous.get("profile_version") != proposed.get(
        "expected_profile_version"
    ):
        previous = {}
    fields = [
        key
        for key in _PROFILE_REVIEW_FIELDS
        if key in proposed
        and (not previous or _profile_value(key, previous.get(key)) != _profile_value(key, proposed.get(key)))
    ]
    after = await named_profile(services, telegram_id, {key: _profile_value(key, proposed.get(key)) for key in fields})
    changes = []
    if fields and previous:
        before = await named_profile(
            services, telegram_id, {key: _profile_value(key, previous.get(key)) for key in fields}
        )
        rows = [
            {"label": PROFILE_LABELS.get(key, "Биография"), "before": describe(before[key]), "after": describe(value)}
            for key, value in after.items()
        ]
        changes.append({"title": "Основные сведения", "rows": rows})
    elif after:
        heading = "Утверждённые сведения" if card.request.status == "approved" else "Поданные сведения"
        changes.append({"title": heading, "note": describe(after)})
    return {
        "section": "Профиль",
        "subject": previous.get("name") or proposed.get("name", ""),
        "reason": card.request.description if previous else "Исходный профиль для сравнения недоступен.",
        "source": None,
        "profile": "",
        "changes": changes,
    }


def _review_workspace(card, review, text, *, rejecting):
    """Expose the review's content and current phase to the native browser screen."""
    request = card.request
    username = getattr(request, "submitter_username", None)
    submitted = getattr(request, "created_at", None)
    if submitted is not None and submitted.tzinfo is None:
        submitted = submitted.replace(tzinfo=timezone.utc)
    return {
        "kind": "request_review",
        "id": str(request.request_id),
        "request_type": request.request_type,
        "status": request.status,
        "submitter": f"@{username.lstrip('@')}" if username else getattr(request, "submitter_display_name", None),
        "submitted_at": submitted.isoformat() if submitted else None,
        "review_note": getattr(request, "review_note", None),
        "issues": summarize_checks(card.issues) if card.issues and request.status == "pending" else "",
        "rejecting": rejecting,
        **(review if review is not None else {"body": text}),
    }


async def _review_content(services, telegram_id, card, *, review=None, attribution=True):
    """Build the review card body and the current decision availability."""
    if review is not None:
        parts = [
            " · ".join(filter(None, (review["section"], review["subject"]))),
            review["reason"],
            review["source"],
            ("Новые посты\n" + "\n".join(review["posts"])) if review.get("posts") else "",
            review["profile"],
            review_change_text(
                review["changes"], review["subject"], explicit_values=card.request.request_type == "character_profile"
            ),
        ]
        if card.request.status == "pending" and card.issues:
            parts.insert(
                0, copy_text("form_review._review_content.text_12").strip() + "\n" + summarize_checks(card.issues)
            )
        if card.request.status != "pending":
            parts.append(VALUE_LABELS.get(card.request.status, card.request.status))
            parts.append(card.request.review_note or "")
        if attribution:
            parts.insert(0, request_attribution(card.request))
        return "\n\n".join(filter(None, parts))
    if card.request.request_type == "character_registration":
        text = await registration_description(services, telegram_id, card.snapshot)
    else:
        text = (
            render_import_overview(card.snapshot)
            if "profile" in card.snapshot
            else describe(await named_profile(services, telegram_id, card.snapshot))
        )
    if card.request.request_type == "post":
        if len(links := post_links(card.snapshot)) > 1:
            text = "Посты в заявке\n\n" + "\n".join(links)
        else:
            text = copy_text("form_review._review_content.text_01", value=links[0] if links else "ссылка не указана")
        if purpose := POST_PURPOSES.get(card.request.payload.get("post_purpose")):
            text += "\nЦель: " + purpose
        if card.request.description:
            text += copy_text("form_effects._change_confirmation.text_02") + card.request.description
    if attribution:
        text = request_attribution(card.request) + "\n\n" + text
    if card.request.payload.get("effects") and not (card.effect_changes or card.effects):
        text += copy_text("form_review._review_content.text_08") + await describe_effects(
            services, telegram_id, card.request.payload["effects"]
        )
    if card.snapshot.get("target_profile") or card.snapshot.get("target_puppets"):
        text += "\n\n" + describe_target_profile(card.snapshot)
    if card.effect_changes:
        text += copy_text("form_review._review_content.text_09") + await describe_effect_changes(
            services, telegram_id, card.effect_changes
        )
    elif card.effects:
        text += copy_text("form_review._review_content.text_09") + await describe_effects(
            services, telegram_id, card.effects
        )
    if attribution:
        if card.request.status != "pending":
            text += copy_text(
                "form_review._review_content.text_11", value=VALUE_LABELS.get(card.request.status, card.request.status)
            )
        elif card.issues:
            blockers = copy_text("form_review._review_content.text_12") + summarize_checks(card.issues)
            text = blockers.strip() + "\n\n" + text
        elif card.can_approve:
            text += copy_text("form_review._review_content.text_13")
    return text


def _review_controls(card):
    """Select the actions offered for this request type and review status."""
    request_id = card.request.request_id
    rows = [[(copy_text("form_review._review_controls.text_01"), f"sw:reject:{request_id}:{card.version}")]]
    if card.request.subject_character_id is not None and not card.snapshot.get("target_dossier"):
        rows.insert(0, [(copy_text("form_review._review_controls.text_02"), f"sw:reffects:{request_id}")])
    registration_id = getattr(card.request, "registration_request_id", None)
    if registration_id is not None:
        rows.append([(copy_text("form_review._review_controls.text_03"), f"sw:req:{registration_id}")])
    if copy_text("registration.dossier_confirm_clan_required") in card.issues:
        confirm_clan = copy_text("registration.dossier_confirm_clan_action")
        rows.insert(0, [(confirm_clan, f"sw:rclan:{request_id}:{card.version}")])
    if "profile" in card.snapshot:
        rows.insert(0, [(copy_text("form_review._review_controls.text_04"), f"sw:rvview:{request_id}")])
        rows.extend(
            [
                [
                    (copy_text("form_review._review_controls.text_05"), f"sw:rsources:{request_id}"),
                    (copy_text("dialog.DossierEditor.extensions.text_09"), f"sw:redit:{request_id}:0"),
                ],
                [(copy_text("review_checks._category.text_01"), f"sw:refs:{request_id}:0")],
            ]
        )
        rows.append([(copy_text("form_review._review_controls.text_08"), f"sw:rlist:{request_id}")])
        rows.append([(copy_text("form_review._review_controls.text_09"), f"sw:rext:{request_id}")])
    if card.can_approve:
        rows.insert(0, [(copy_text("form_review._review_controls.text_10"), f"sw:approve:{request_id}:{card.version}")])
    elif card.issues:
        rows.insert(0, [(copy_text("form_review._review_controls.text_11"), f"sw:rchecks:{request_id}:0")])
    if card.request.status != "pending":
        rows = [[(copy_text("form_review._review_controls.text_12"), f"sw:req:{request_id}")]]
        if "profile" in card.snapshot:
            rows.insert(0, [(copy_text("form_review._review_controls.text_04"), f"sw:rvview:{request_id}")])
    rows.append([(copy_text("form_review._review_controls.text_14"), "sw:qback")])
    return rows


async def review_checks(message, services, telegram_id, request_id, page):
    """Group current blockers before offering individual or shared corrections."""
    await show_issue_groups(message, services, telegram_id, request_id, page)


async def review_entries(message, services, telegram_id, state):
    """Offer additions and removals for the selected review collection."""
    data = state.payload
    section = data["section"]
    snapshot = data["snapshot"]
    entries = (
        snapshot["inventory"][data["parent_index"]]["modifications"]
        if section == "modifications"
        else snapshot[section]
    )
    values = [(copy_text("form_catalog_admin.show_entries.text_04"), {"add": True})]
    ordered = (
        sorted(enumerate(entries), key=lambda pair: rank_order(pair[1]))
        if section == "techniques"
        else enumerate(entries)
    )
    for index, entry in ordered:
        title = (
            entry
            if isinstance(entry, str)
            else entry.get("name") or entry.get("code") or entry.get("village") or entry.get("rank") or str(index + 1)
        )
        values.append((copy_text("form_review.review_entries.text_02", title=title), {"remove": index}))
    await choose_state(
        message,
        services,
        telegram_id,
        "review_entry",
        data,
        (
            copy_text("form_review.review_entries.text_03", value=len(entries))
            if entries
            else copy_text("form_review.review_entries.text_04")
        ),
        values,
        state,
        title=next(title for key, title, _ in COLLECTIONS if key == section),
    )


async def save_review_snapshot(message, services, telegram_id, state, snapshot):
    """Validate corrections before replacing the separate review draft."""
    try:
        canonical = DossierSnapshot.from_dict(snapshot).to_dict()
    except ValueError as exc:
        raise _field_error(exc) from exc
    await services.moderation.save_review_draft(
        telegram_id=telegram_id,
        request_id=state.payload["request_id"],
        snapshot=canonical,
        expected_version=state.payload["version"],
    )
    await finish_review_input(services, telegram_id)
    await review_card(message, services, telegram_id, state.payload["request_id"])


async def review_fields(message, services, telegram_id, request_id, page):
    """Start with dossier sections while preserving flat profile-change corrections."""
    card = await services.moderation.get_review_card(telegram_id=telegram_id, request_id=request_id)
    if "profile" in card.snapshot:
        await show_editor(
            message,
            services,
            telegram_id,
            {"request_id": request_id, "version": card.version, "snapshot": card.snapshot},
        )
        return
    fields = [
        (LABELS.get(key, key), key)
        for key in card.snapshot
        if key in PROFILE_LABELS or key in {"rank_id", "clan_id", "village_id"}
    ]
    values = fields[page : page + 8]
    if page + 8 < len(fields):
        values.append((copy_text("dossier_pages.dossier_page.text_02"), f"page:{page+8}"))
    await choose_state(
        message,
        services,
        telegram_id,
        "review_field",
        {"request_id": request_id, "version": card.version, "snapshot": card.snapshot},
        copy_text("form_review.review_fields.text_02"),
        values,
        title=copy_text("form_review.review_fields.text_03", request_id=request_id),
    )


async def fix_review_issue(message, services, telegram_id, parts):
    """Open the exact current blocker, rejecting changed list positions and versions."""
    request_id, version, index = number(parts[0]), version_number(parts[1]), version_number(parts[2])
    preview = await services.moderation.get_review_card(telegram_id=telegram_id, request_id=request_id)
    if preview.request.status != "pending" or preview.version != version or index >= len(preview.issues):
        raise ConflictError(copy_text("form_review.fix_review_issue.text_01"))
    issue = preview.issues[index]
    if issue_fingerprint(issue) != parts[3]:
        raise ConflictError(copy_text("form_review.fix_review_issue.text_01"))
    path, _ = issue_parts(issue)
    data = {"request_id": request_id, "version": version, "snapshot": preview.snapshot}
    if is_catalog_issue(issue):
        refs = await services.catalogs.list_references(telegram_id=telegram_id, request_id=request_id)
        ref = next((ref for ref in refs if ref["path"] == path), None)
        if ref is None:
            raise ConflictError(copy_text("form_review.fix_review_issue.text_03"))
        await reference_matches(message, services, telegram_id, {**data, "reference": ref})
        return
    entry = entry_for_path(preview.snapshot, path, preview.issues)
    if entry is None:
        await review_fields(message, services, telegram_id, request_id, 0)
    elif entry.prefix.startswith("stats.") and not path.endswith(".code"):
        await edit_stat(message, services, telegram_id, data, entry)
    elif await offer_technique_conflict(message, services, telegram_id, data, path):
        return
    elif await offer_missing_extension(message, services, telegram_id, data, path):
        return
    elif path in {field.path for field in editable_fields(DossierSnapshot.from_dict(preview.snapshot))}:
        await edit_field(message, services, telegram_id, data, path, title=entry.label)
    else:
        await show_editor(message, services, telegram_id, {**data, "category": entry.category, "entry": entry.prefix})


async def review_extensions(message, services, telegram_id, request_id):
    """Select equipment before proposing a typed instance capability or filling."""
    card = await services.moderation.get_review_card(telegram_id=telegram_id, request_id=request_id)
    if "profile" not in card.snapshot:
        raise ApplicationValidationError(copy_text("form_review.review_extensions.text_01"))
    data = {"request_id": request_id, "version": card.version, "snapshot": card.snapshot}
    await _review_extension_items(message, services, telegram_id, data)


async def _review_extension_items(message, services, telegram_id, data, previous=None):
    """List a bounded page of equipment that can have typed extensions."""
    items = data["snapshot"]["inventory"]
    page = data.get("page", 0)
    start = page * 8
    if not items:
        await say(
            message,
            message_card(
                copy_text("form_review._review_extension_items.text_01"),
                copy_text("form_review._review_extension_items.text_02"),
            ),
        )
        return
    if page < 0 or start >= len(items):
        raise ApplicationValidationError(copy_text("dialog.DossierEditor.extensions.text_01"))
    values = [(item["name"], index) for index, item in enumerate(items[start : start + 8], start)]
    if page:
        values.append((copy_text("dossier_pages.dossier_page.text_01"), {"page": page - 1}))
    if start + 8 < len(items):
        values.append((copy_text("dossier_pages.dossier_page.text_02"), {"page": page + 1}))
    await choose_state(
        message,
        services,
        telegram_id,
        "review_extension_item",
        data,
        copy_text("form_review._review_extension_items.text_06"),
        values,
        previous,
        title=copy_text("form_review._review_extension_items.text_07"),
    )


async def _choice_review_extension_item(message, services, telegram_id, state, value):
    """Select the inventory entry for extension editing."""
    data = deepcopy(state.payload)
    if isinstance(value, dict) and "page" in value:
        data["page"] = value["page"]
        await _review_extension_items(message, services, telegram_id, data, state)
        return
    if not isinstance(value, int) or not 0 <= value < len(data["snapshot"]["inventory"]):
        raise ApplicationValidationError(copy_text("dialog.DossierEditor.extensions.text_08"))
    data["item_index"] = value
    choices = [
        (label, {"index": index, "enabled": enabled})
        for label, index, enabled in inventory_extension_choices(data["snapshot"]["inventory"][value])
    ]
    await choose_state(
        message,
        services,
        telegram_id,
        "review_extension",
        data,
        copy_text("form_review._choice_review_extension_item.text_02"),
        choices,
        state,
        title=data["snapshot"]["inventory"][value]["name"],
    )


async def _choice_review_extension(message, services, telegram_id, state, value):
    """Apply the selected addition or removal of an inventory extension."""
    data = state.payload
    snapshot = DossierSnapshot.from_dict(data["snapshot"])
    try:
        changed = set_inventory_extension(
            snapshot, data["item_index"], INVENTORY_EXTENSIONS[value["index"]][0], value["enabled"]
        )
    except (IndexError, KeyError, ValueError) as exc:
        raise ApplicationValidationError(copy_text("form_review._choice_review_extension.text_01")) from exc
    await save_review_snapshot(message, services, telegram_id, state, changed.to_dict())


async def _choice_review_field(message, services, telegram_id, state, value):
    """Open the input for a selected dossier correction."""
    data = deepcopy(state.payload)
    if value.startswith("page:"):
        await review_fields(message, services, telegram_id, data["request_id"], int(value.split(":")[1]))
    else:
        if "profile" in data["snapshot"]:
            await edit_field(message, services, telegram_id, data, value, state)
            return
        changed = await state_set(services, telegram_id, "review_text", {**data, "field": value}, state)
        await say(
            message,
            message_card(
                copy_text("form_review._choice_review_field.text_01"),
                copy_text("form_review._choice_review_field.text_02"),
            ),
            review_input_controls(changed),
        )


async def _choice_review_field_value(message, services, telegram_id, state, value):
    """Apply the displayed choice through the same typed correction as free text."""
    await _message_review_text(message, services, telegram_id, state, value)


async def _choice_review_collection(message, services, telegram_id, state, value):
    """Select the collection being edited in the reviewer draft."""
    data = deepcopy(state.payload)
    data["section"] = value
    if value == "modifications":
        values = [
            (item["name"] or copy_text("form_review._choice_review_collection.text_01", value=index + 1), index)
            for index, item in enumerate(data["snapshot"]["inventory"])
        ]
        await choose_state(
            message,
            services,
            telegram_id,
            "review_parent",
            data,
            (
                copy_text("form_review._choice_review_collection.text_02")
                if values
                else copy_text("form_review._choice_review_collection.text_03")
            ),
            values,
            state,
            title=copy_text("review_editor._group.text_08"),
        )
    else:
        changed = await state_set(services, telegram_id, "review_entry", data, state)
        await review_entries(message, services, telegram_id, changed)


async def _choice_review_parent(message, services, telegram_id, state, value):
    """Use the selected parent for the current inventory correction."""
    data = deepcopy(state.payload)
    data["parent_index"] = value
    changed = await state_set(services, telegram_id, "review_entry", data, state)
    await review_entries(message, services, telegram_id, changed)


async def _choice_review_entry(message, services, telegram_id, state, value):
    """Open the selected review collection entry for editing."""
    data = deepcopy(state.payload)
    if value.get("add"):
        changed = await state_set(services, telegram_id, "review_add_name", data, state)
        await say(
            message,
            message_card(
                copy_text("form_catalog_admin.show_card.text_05"),
                copy_text("form_review._choice_review_entry.text_02"),
            ),
            review_input_controls(changed),
        )
    else:
        snapshot = data["snapshot"]
        section = data["section"]
        entries = (
            snapshot["inventory"][data["parent_index"]]["modifications"]
            if section == "modifications"
            else snapshot[section]
        )
        if section == "inventory" and any((item["parent_key"] == entries[value["remove"]]["key"] for item in entries)):
            raise ApplicationValidationError(copy_text("dialog.DossierEditor.remove.text_09"))
        if section == "features":
            try:
                require_feature_removable(DossierSnapshot.from_dict(snapshot), value["remove"])
            except ValueError as exc:
                raise ApplicationValidationError(str(exc)) from exc
        entries.pop(value["remove"])
        await save_review_snapshot(message, services, telegram_id, state, snapshot)


async def _message_review_text(message, services, telegram_id, state, text):
    """Validate and save typed text for a selected review field."""
    data = deepcopy(state.payload)
    snapshot = data["snapshot"]
    try:
        if "profile" in snapshot:
            typed_snapshot = DossierSnapshot.from_dict(snapshot)
            choices = choices_for(typed_snapshot, data["field"])
            text = converted_text(typed_snapshot, data["field"], text, choices)
            snapshot = set_field(typed_snapshot, data["field"], text).to_dict()
        else:
            snapshot[data["field"]] = typed_value(data["field"], text)
    except ApplicationValidationError:
        raise
    except ValueError as exc:
        raise _field_error(exc) from exc
    await services.moderation.save_review_draft(
        telegram_id=telegram_id, request_id=data["request_id"], snapshot=snapshot, expected_version=data["version"]
    )
    await finish_review_input(services, telegram_id)
    await review_card(message, services, telegram_id, data["request_id"])


async def _message_review_stat(message, services, telegram_id, state, text):
    """Validate all stat components before saving the review draft once."""
    values = [value.strip() for value in text.split(";")]
    if len(values) != 3 or not all(values):
        raise ApplicationValidationError(copy_text("form_review._message_review_stat.text_01"))
    data = state.payload
    try:
        snapshot = DossierSnapshot.from_dict(data["snapshot"])
        for component, value in zip(("base", "bonus", "temporary"), values):
            snapshot = set_field(snapshot, f"{data['stat_prefix']}.{component}", value)
    except ValueError as exc:
        raise _field_error(exc) from exc
    await save_review_snapshot(message, services, telegram_id, state, snapshot.to_dict())


def _field_error(error):
    """Format a reviewer-facing validation error for the edited field."""
    message = str(error)
    if not message.startswith(
        (
            copy_text("form_review._field_error.text_01"),
            copy_text("form_review._field_error.text_02"),
            copy_text("form_review._field_error.text_03"),
        )
    ):
        message = copy_text("form_review._field_error.text_04")
    return ApplicationValidationError(message)


async def _message_review_add_name(message, services, telegram_id, state, text):
    """Add an entry to the reviewer draft using the supplied name."""
    data = deepcopy(state.payload)
    section = data["section"]
    snapshot = data["snapshot"]
    name = text.strip()
    if not name:
        raise ApplicationValidationError(copy_text("dialog._updated_entry.text_01"))
    if section in {"classes", "elements"}:
        entry = name
    else:
        key = {"stats": "code", "reputations": "village", "mission_statistics": "rank"}.get(section, "name")
        entry = {key: name}
        if section == "inventory":
            entry["key"] = "item-" + uuid4().hex[:16]
        elif section == "features" and snapshot.get("schema_version") == 2:
            entry["key"] = "feature-" + uuid4().hex[:16]
    entries = (
        snapshot["inventory"][data["parent_index"]]["modifications"]
        if section == "modifications"
        else snapshot[section]
    )
    entries.append(entry)
    await save_review_snapshot(message, services, telegram_id, state, snapshot)


async def _message_reject_reason(message, services, telegram_id, state, text):
    """Reject a current review and send a separate decision receipt with its reason."""
    data = deepcopy(state.payload)
    card = await services.moderation.get_review_card(telegram_id=telegram_id, request_id=data["request_id"])
    if card.version != data["version"]:
        raise ConflictError(copy_text("form_review._message_reject_reason.text_01"))
    result = await services.moderation.reject_request(
        telegram_id=telegram_id, request_id=data["request_id"], reason=text
    )
    next_rows = _next_review(state)
    await finish_review_input(services, telegram_id)
    if in_workspace() and result.request_type != "mission":
        await review_card(message, services, telegram_id, result.request_id)
        return
    with new_messages():
        await say(
            message,
            message_card(
                copy_text("form_review._message_reject_reason.text_02", request_id=data["request_id"]),
                copy_text("form_review._message_reject_reason.text_03", text=text),
                icon=copy_text("icons.rejected"),
            ),
            *([next_rows] if next_rows else []),
        )


def _next_review(state):
    """Keep the next-request action on receipts that started in the queue."""
    if state and (state.step == "review_queue" or state.payload.get("_review_queue")):
        return [[(copy_text("queue.next_request"), "sw:qnext")]]
    return []


async def handle_review_callback(message, services, telegram_id, action, parts):
    """Route review actions through application services that recheck access."""
    # Each callback keeps its own shape guard beside the authorized operation.
    # pylint: disable=too-many-branches
    if action == "review" and len(parts) == 1:
        await review_card(message, services, telegram_id, number(parts[0]))
    elif action == "rclan" and len(parts) == 2:
        request_id, revision = number(parts[0]), version_number(parts[1])
        await services.moderation.confirm_import_clan(
            telegram_id=telegram_id, request_id=request_id, expected_revision=revision
        )
        await review_card(message, services, telegram_id, request_id)
    elif action == "rchecks" and len(parts) == 2:
        await review_checks(message, services, telegram_id, number(parts[0]), version_number(parts[1]))
    elif action == "rbgroup" and len(parts) == 5:
        await open_issue_group(message, services, telegram_id, parts)
    elif action == "rbstart" and len(parts) == 4:
        await start_batch(message, services, telegram_id, parts)
    elif action == "rstatcode" and len(parts) == 3:
        request_id, version, index = number(parts[0]), version_number(parts[1]), version_number(parts[2])
        preview = await services.moderation.get_review_card(telegram_id=telegram_id, request_id=request_id)
        if (
            preview.request.status != "pending"
            or preview.version != version
            or index >= len(preview.snapshot.get("stats", ()))
        ):
            raise ConflictError(copy_text("form_review.handle_review_callback.text_01"))
        await edit_field(
            message,
            services,
            telegram_id,
            {"request_id": request_id, "version": version, "snapshot": preview.snapshot},
            f"stats.{index}.code",
            title=copy_text("form_review.handle_review_callback.text_02"),
        )
    elif action == "rfix" and len(parts) == 4:
        await fix_review_issue(message, services, telegram_id, parts)
    elif action == "approve" and len(parts) == 2:
        result = await services.moderation.approve_request(
            telegram_id=telegram_id, request_id=number(parts[0]), expected_version=version_number(parts[1])
        )
        state = await services.conversations.get(telegram_id=telegram_id)
        next_rows = _next_review(state)
        await finish_review_input(services, telegram_id)
        if in_workspace() and result.request_type != "mission":
            await review_card(message, services, telegram_id, result.request_id)
            return True
        with new_messages():
            await say(
                message,
                message_card(
                    copy_text("form_review.handle_review_callback.text_03", request_id=result.request_id),
                    copy_text("form_review.handle_review_callback.text_04"),
                    icon=copy_text("icons.success"),
                ),
                *([next_rows] if next_rows else []),
            )
    elif action == "reject" and len(parts) == 2:
        card = await services.moderation.get_review_card(telegram_id=telegram_id, request_id=number(parts[0]))
        if card.request.status != "pending" or card.version != version_number(parts[1]):
            raise ConflictError(copy_text("form_review._message_reject_reason.text_01"))
        state = await state_set(
            services, telegram_id, "reject_reason", {"request_id": card.request.request_id, "version": card.version}
        )
        if in_workspace() and card.request.request_type != "mission":
            await review_card(message, services, telegram_id, card.request.request_id, rejection_state=state)
        else:
            await say(
                message,
                message_card(
                    copy_text("form_review.handle_review_callback.text_06", request_id=card.request.request_id),
                    copy_text("form_review.handle_review_callback.text_07"),
                ),
                review_input_controls(state),
            )
    elif action == "redit" and len(parts) == 2:
        await review_fields(message, services, telegram_id, number(parts[0]), int(parts[1]))
    elif action == "refs" and len(parts) == 2:
        await references(message, services, telegram_id, number(parts[0]), int(parts[1]))
    elif action == "rext" and len(parts) == 1:
        await review_extensions(message, services, telegram_id, number(parts[0]))
    elif action == "rlist" and len(parts) == 1:
        card = await services.moderation.get_review_card(telegram_id=telegram_id, request_id=number(parts[0]))
        if "profile" not in card.snapshot:
            raise ApplicationValidationError(copy_text("form_review.review_extensions.text_01"))
        await choose_state(
            message,
            services,
            telegram_id,
            "review_collection",
            {"request_id": card.request.request_id, "version": card.version, "snapshot": card.snapshot},
            copy_text("form_changes.choose_change_kind.text_05"),
            [(title, section) for section, title, _ in COLLECTIONS],
            title=copy_text("form_review.handle_review_callback.text_10"),
        )
    else:
        return False
    return True
