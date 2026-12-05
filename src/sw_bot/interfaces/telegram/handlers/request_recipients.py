"""Persist optional notification targets independently of review authorization."""

import re
from copy import deepcopy

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.messages import text as copy_text

from .form_common import choose_state, state_set
from .import_view import show_import


def recipient_label(row):
    """Prefer a Telegram username without making one mandatory for administrators."""
    if row.get("username"):
        return "@" + row["username"].lstrip("@")
    name = " ".join(filter(None, (row.get("first_name"), row.get("last_name"))))
    return (name or copy_text("request_recipients.recipient_label.text_01")) + copy_text(
        "request_recipients.recipient_label.text_02"
    )


async def _candidates(services, telegram_id, origin):
    """Load the administrators eligible to receive a notification for this request."""
    data = origin["payload"]
    if origin["kind"] == "import":
        context = {"draft_id": data["draft_id"]}
    elif origin["step"] == "registration_confirm":
        return []  # Legacy confirmation state opened before questionnaire routing changed.
    elif origin["step"] == "mission_choice":
        context = {"mission_id": data["mission_id"]}
    elif data.get("mode") == "target" and data.get("administrative"):
        return await services.dossier_changes.notification_recipients(
            telegram_id=telegram_id, character_id=data["character_id"], administrative=True
        )
    else:
        context = {"character_id": data["character_id"]}
    return await services.workflow.list_notification_recipients(telegram_id=telegram_id, **context)


async def open_recipient_picker(message, services, telegram_id, state, *, imported=False):
    """Keep the original confirmation intact until the player saves a choice."""
    origin = {"kind": "import" if imported else "form", "step": state.step, "payload": deepcopy(state.payload)}
    data = {"origin": origin, "selected": state.payload.get("recipient_user_ids"), "offset": 0}
    await show_recipient_picker(message, services, telegram_id, data, state)


async def show_recipient_picker(message, services, telegram_id, data, previous):
    """Refresh authorized candidates on every view, including resumed dialogs."""
    candidates = await _candidates(services, telegram_id, data["origin"])
    selected = data.get("selected")
    selected_ids = _default_ids(candidates) if selected is None else set(selected)
    offset = data.get("offset", 0)
    page = candidates[offset : offset + 10]
    lines = [copy_text("request_recipients.show_recipient_picker.text_01")]
    options = []
    for row in page:
        checked = row["user_id"] in selected_ids
        label = recipient_label(row)
        role = (
            copy_text("request_recipients.show_recipient_picker.text_02")
            if row["is_superadmin"]
            else copy_text("request_recipients.show_recipient_picker.text_03")
        )
        lines.append(f"{copy_text('icons.extra_32') if checked else copy_text('icons.extra_33')} {label} · {role}")
        options.append(
            (
                f"{copy_text('icons.extra_32') if checked else copy_text('icons.extra_33')} {label}"[:80],
                {"toggle": row["user_id"]},
            )
        )
    if not candidates:
        lines.append(copy_text("request_recipients.show_recipient_picker.text_04"))
    if offset:
        options.append((copy_text("form_catalog_admin.show_entries.text_01"), {"offset": max(0, offset - 10)}))
    if offset + 10 < len(candidates):
        options.append((copy_text("form_catalog_admin.show_entries.text_02"), {"offset": offset + 10}))
    options.extend(
        [
            (copy_text("request_recipients.show_recipient_picker.text_07"), "input"),
            (copy_text("request_recipients.show_recipient_picker.text_08"), "default"),
            (copy_text("request_recipients.show_recipient_picker.text_09"), "save"),
            (copy_text("dossier_pages.dossier_page.text_01"), "back"),
        ]
    )
    await choose_state(
        message,
        services,
        telegram_id,
        "notification_recipients",
        data,
        "\n\n".join(lines),
        options,
        previous,
        title=copy_text("form_common.choose_state.text_04"),
    )


async def _return_to_confirmation(message, services, telegram_id, state, *, save):
    """Return from notification recipient selection to the owning confirmation screen."""
    origin = state.payload["origin"]
    data = deepcopy(origin["payload"])
    if not save and data.get("mode") == "target" and data.get("administrative"):
        await _candidates(services, telegram_id, origin)
    if save:
        selected = state.payload.get("selected")
        candidates = await _candidates(services, telegram_id, origin)
        allowed = {row["user_id"] for row in candidates}
        if selected is not None and (not selected or not set(selected).issubset(allowed)):
            raise ApplicationValidationError(copy_text("request_recipients._return_to_confirmation.text_01"))
        data["recipient_user_ids"] = selected
        data["recipient_labels"] = [
            recipient_label(row) for row in candidates if selected is not None and row["user_id"] in selected
        ]
    if origin["kind"] == "import":
        await state_set(services, telegram_id, origin["step"], data, state)
        await show_import(message, services, telegram_id, data["draft_id"])
        return
    confirmation = data["_confirmation"]
    await choose_state(
        message,
        services,
        telegram_id,
        origin["step"],
        data,
        confirmation["text"],
        confirmation["values"],
        state,
        title=confirmation["title"],
    )


async def choose_recipients(message, services, telegram_id, state, value):
    """Toggle one stable user ID or restore the original confirmation."""
    data = deepcopy(state.payload)
    if data["origin"]["step"] == "registration_confirm":
        await _return_to_confirmation(message, services, telegram_id, state, save=False)
        return
    if value in ("save", "back"):
        await _return_to_confirmation(message, services, telegram_id, state, save=value == "save")
        return
    if value == "input":
        from sw_bot.interfaces.telegram.controls import send  # pylint: disable=import-outside-toplevel
        from sw_bot.interfaces.telegram.style import card  # pylint: disable=import-outside-toplevel

        changed = await state_set(
            services, telegram_id, "notification_recipient_input", {**data, "choices": ["return"]}, state
        )
        await send(
            message,
            card(
                copy_text("form_common.choose_state.text_04"),
                copy_text("request_recipients.choose_recipients.text_02"),
            ),
            [[(copy_text("dossier_pages.dossier_page.text_01"), f"sw:f:{changed.draft_id}:{changed.revision}:0")]],
        )
        return
    if value == "default":
        data["selected"] = None
    elif isinstance(value, dict) and "offset" in value:
        data["offset"] = value["offset"]
    elif isinstance(value, dict) and "toggle" in value:
        candidates = await _candidates(services, telegram_id, data["origin"])
        allowed = {row["user_id"] for row in candidates}
        user_id = value["toggle"]
        if user_id not in allowed:
            raise ApplicationValidationError(copy_text("request_recipients.choose_recipients.text_04"))
        selected = _default_ids(candidates) if data.get("selected") is None else set(data["selected"])
        selected.symmetric_difference_update({user_id})
        data["selected"] = sorted(selected)
    await show_recipient_picker(message, services, telegram_id, data, state)


def _default_ids(candidates):
    """Return the village reviewers selected before any explicit choice."""
    return {row["user_id"] for row in candidates if row["is_default"]}


async def message_recipient_names(message, services, telegram_id, state, text):
    """Resolve only current eligible usernames; arbitrary usernames are never recipients."""
    candidates = await _candidates(services, telegram_id, state.payload["origin"])
    by_name = {row["username"].lstrip("@").casefold(): row["user_id"] for row in candidates if row.get("username")}
    names = [name.lstrip("@").casefold() for name in re.split(r"[\s,;]+", text.strip()) if name]
    if not names or any(name not in by_name for name in names):
        raise ApplicationValidationError(copy_text("request_recipients.message_recipient_names.text_01"))
    await show_recipient_picker(
        message, services, telegram_id, {**state.payload, "selected": sorted({by_name[name] for name in names})}, state
    )


async def return_to_recipients(message, services, telegram_id, state, _value):
    """Restore the picker without consuming another text message."""
    await show_recipient_picker(message, services, telegram_id, state.payload, state)
