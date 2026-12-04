"""Small typed administration forms for native village records."""

from copy import deepcopy
from hashlib import sha256

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.application.policies import require_village_admin
from sw_bot.interfaces.telegram.controls import number, send
from sw_bot.interfaces.telegram.presentation import VALUE_LABELS
from sw_bot.interfaces.telegram.style import card
from sw_bot.interfaces.telegram.text import new_messages
from sw_bot.messages import text as copy_text

from .card_media import entity_card
from .form_common import choose_state, finish_review_input, state_set, token
from .village_management_fields import ENUMS, FIELDS, REFERENCE_KINDS, SECTION_TITLES

MANAGEMENT_ACTIONS = frozenset({"vmanage", "vmedit", "vmnew"})


async def _record_choices(
    message,
    services,
    telegram_id,
    step,
    payload,
    text,
    values,
    previous=None,
    *,
    title=copy_text("form_common.choices.text_01"),
):
    """Retain building images in record forms while lists remain independent screens."""
    building_id = payload.get("entry_id") if payload.get("section") == "buildings" else None
    if building_id is not None and payload.get("action") not in {"section", "entry"}:
        async with entity_card(
            services,
            telegram_id,
            "building",
            building_id,
            view_callback=f"sw:vmedit:{payload['village_id']}:buildings:{building_id}",
        ):
            return await choose_state(
                message, services, telegram_id, step, payload, text, values, previous, title=title
            )
    return await choose_state(message, services, telegram_id, step, payload, text, values, previous, title=title)


async def _home(message, services, telegram_id, village_id, previous=None):
    """Display the village administration sections permitted for the current actor."""
    village = await services.villages.get_admin_details(telegram_id=telegram_id, village_id=village_id)
    sections = ["profile", "teams", "organizations", "documents"]
    if village.data["buildings_enabled"]:
        sections.append("buildings")
    if village.data["budget_enabled"]:
        sections.append("treasury")
    if village.data["code"] != "suna":
        sections.append("awareness")
    await _record_choices(
        message,
        services,
        telegram_id,
        "village_manage",
        {"village_id": village_id, "action": "section"},
        copy_text("village_management._home.text_01"),
        [(SECTION_TITLES[key], key) for key in sections] + [(copy_text("village_management._home.text_02"), "village")],
        previous,
        title=copy_text("village_management._home.text_03", name=village.name),
    )


async def handle_village_management_callback(message, services, telegram_id, action, parts):
    """Authorize the target before entering a record or a section list."""
    if action not in MANAGEMENT_ACTIONS:
        return False
    if action == "vmanage" and len(parts) == 1:
        await _home(message, services, telegram_id, number(parts[0]))
    elif action in {"vmedit", "vmnew"} and len(parts) == (3 if action == "vmedit" else 2):
        section = parts[1]
        if section not in FIELDS:
            raise ValueError("invalid village section")
        await _open_editor(
            message, services, telegram_id, number(parts[0]), section, number(parts[2]) if action == "vmedit" else None
        )
    else:
        raise ValueError("invalid village management")
    return True


async def _list(message, services, telegram_id, data, previous=None, offset=0):
    """List village records in the selected administration section."""
    method = (
        services.village_admin.list_choices if data["section"] == "awareness" else services.village_admin.list_entries
    )
    context = {"kind": "village"} if data["section"] == "awareness" else {"section": data["section"]}
    result = await method(telegram_id=telegram_id, village_id=data["village_id"], cursor=offset, limit=8, **context)
    options = [(row["name"][:80], {"entry": row["id"]}) for row in result["items"]]
    if offset:
        options.append((copy_text("form_catalog_admin.show_entries.text_01"), {"offset": max(0, offset - 8)}))
    if result["has_more"]:
        options.append((copy_text("form_catalog_admin.show_entries.text_02"), {"offset": result["next_cursor"]}))
    if data["section"] != "awareness":
        options.append((copy_text("inventory_effects.InventoryEffectPresenter.effect.text_01"), {"entry": None}))
    options.append((copy_text("dossier_pages.dossier_page.text_01"), "home"))
    await _record_choices(
        message,
        services,
        telegram_id,
        "village_manage",
        {**data, "action": "entry"},
        (
            copy_text("review_editing.show_editor.text_04")
            if result["items"]
            else copy_text("village_management._list.text_06")
        ),
        options,
        previous,
        title=SECTION_TITLES[data["section"]],
    )


async def _open_editor(message, services, telegram_id, village_id, section, entry_id=None, previous=None):
    """Open a village record form with the current values and editing revision."""
    editor = await services.village_admin.get_editor(
        telegram_id=telegram_id, village_id=village_id, section=section, entry_id=entry_id
    )
    data = {
        "village_id": village_id,
        "section": section,
        "entry_id": editor["entry_id"],
        "revision": editor["revision"],
        "original": editor["values"],
        "changes": {},
        "names": editor.get("reference_names", {}),
        "member_names": editor.get("member_names", {}),
        "supports_members": editor.get("supports_members", section in {"teams", "organizations"}),
    }
    await _editor(message, services, telegram_id, data, previous)


def _current(data):
    """Reload the village record associated with the active editing step."""
    return {**data["original"], **data["changes"]}


def _value(data, field, value):
    """Validate the entered value for the active village field."""
    if field == "map_cell":
        values = _current(data)
        return (
            f"X = {values['map_x']}, Y = {values['map_y']}"
            if values.get("map_x") is not None
            else copy_text("dossier_view._text.text_01")
        )
    if value is None:
        return copy_text("dossier_view._text.text_01")
    if field.endswith("_id"):
        return data["names"].get(field, copy_text("village_management._value.text_03"))
    if isinstance(value, bool):
        return (
            copy_text("inventory_effects._value.text_02")
            if value
            else copy_text("inventory_effects.compact_effect_blocks.text_02")
        )
    kind = next((spec[2] for spec in FIELDS[data["section"]] if spec[0] == field), None)
    for label, choice in ENUMS.get(kind, ()):
        if value == choice:
            return label
    return VALUE_LABELS.get(str(value), str(value))


def _editor_text(data, *, full=False):
    """Build the village editor body from the current draft fields."""
    values = _current(data)
    lines = []
    for field, label, _ in FIELDS[data["section"]]:
        text = _value(data, field, values.get(field))
        if not full and len(text) > 400:
            text = text[:400] + "…"
        lines.append(f"{label}: {text}")
    if data["section"] == "treasury":
        lines.insert(0, copy_text("village_management._editor_text.text_01", value=values.get("budget_ryo", 0)))
    if data.get("supports_members", data["section"] in {"teams", "organizations"}):
        members = [
            data["member_names"].get(str(row["character_id"]), copy_text("form_common.text_17"))
            + (f" · {row['role']}" if row.get("role") else "")
            for row in values.get("members", [])
        ]
        lines.extend(
            (
                "",
                copy_text("village_management._editor_text.text_03")
                + (", ".join(members) or copy_text("village_management._editor_text.text_04")),
            )
        )
    if data.get("reason"):
        lines.extend(("", copy_text("village_management._editor_text.text_05") + data["reason"]))
    return "\n".join(lines)


async def _editor(message, services, telegram_id, data, previous=None):
    # Leaving deletion confirmation returns to an ordinary editable record.
    """Show the available fields and actions for the village record draft."""
    data["changes"].pop("delete", None)
    options = [(label, {"field": field}) for field, label, _ in FIELDS[data["section"]]]
    if data.get("supports_members", data["section"] in {"teams", "organizations"}):
        options.append((copy_text("village_view.render_entry_body.text_05"), "members"))
    if data["section"] == "buildings" and data["entry_id"] is not None:
        options.append((copy_text("navigation.character_card.text_05"), "files"))
    if data["section"] in {"documents", "organizations"} and data["entry_id"] is not None:
        options.append((copy_text("imports.show_import.text_12"), "delete"))
    if data.get("reason"):
        options.append((copy_text("village_management._editor.text_04"), "reason"))
    options.extend(
        (
            (copy_text("village_management._editor.text_05"), "preview"),
            (copy_text("dossier_pages.dossier_page.text_01"), "list"),
        )
    )
    await _record_choices(
        message,
        services,
        telegram_id,
        "village_manage",
        {**data, "action": "field"},
        _editor_text(data),
        options,
        previous,
        title=SECTION_TITLES[data["section"]],
    )


async def _input(message, services, telegram_id, data, field, prompt, previous):
    """Ask for a value using the selected village field's input type."""
    state = await state_set(
        services, telegram_id, "village_manage_input", {**data, "field": field, "choices": ["editor"]}, previous
    )
    if data.get("section") == "buildings" and data.get("entry_id") is not None:
        async with entity_card(
            services,
            telegram_id,
            "building",
            data["entry_id"],
            view_callback=f"sw:vmedit:{data['village_id']}:buildings:{data['entry_id']}",
        ):
            await send(
                message,
                card(copy_text("village_management._input.text_01"), prompt),
                [[(copy_text("dossier_pages.dossier_page.text_01"), token(state, 0))]],
            )
    else:
        await send(
            message,
            card(copy_text("village_management._input.text_01"), prompt),
            [[(copy_text("dossier_pages.dossier_page.text_01"), token(state, 0))]],
        )


async def _references(message, services, telegram_id, data, field, kind, previous, offset=0):
    """Load selectable village references for the field being edited."""
    result = await services.village_admin.list_choices(
        telegram_id=telegram_id, village_id=data["village_id"], kind=kind, cursor=offset, limit=8
    )
    options = [
        (row["name"][:80], {"selected": row["id"], "name": row["name"], "code": row.get("code")})
        for row in result["items"]
    ]
    if offset:
        options.append((copy_text("form_catalog_admin.show_entries.text_01"), {"offset": max(0, offset - 8)}))
    if result["has_more"]:
        options.append((copy_text("form_catalog_admin.show_entries.text_02"), {"offset": result["next_cursor"]}))
    options.append((copy_text("dossier_pages.dossier_page.text_01"), "editor"))
    await _record_choices(
        message,
        services,
        telegram_id,
        "village_manage",
        {**data, "action": "reference", "field": field, "reference_kind": kind},
        copy_text("review_editing.show_editor.text_04"),
        options,
        previous,
        title=copy_text("form_common.choices.text_01"),
    )


async def _members(message, services, telegram_id, data, previous, offset=0):
    """Show the member selection for the village roster draft."""
    members = _current(data).get("members", [])
    options = [
        (
            data["member_names"].get(str(row["character_id"]), copy_text("form_common.text_17"))[:70],
            {"member": row["character_id"]},
        )
        for row in members[offset : offset + 8]
    ]
    if offset:
        options.append((copy_text("form_catalog_admin.show_entries.text_01"), {"member_offset": max(0, offset - 8)}))
    if offset + 8 < len(members):
        options.append((copy_text("form_catalog_admin.show_entries.text_02"), {"member_offset": offset + 8}))
    options.extend(
        (
            (copy_text("village_management._members.text_04"), "add_member"),
            (copy_text("dossier_pages.dossier_page.text_01"), "editor"),
        )
    )
    await _record_choices(
        message,
        services,
        telegram_id,
        "village_manage",
        {**data, "action": "members"},
        copy_text("village_management._members.text_06"),
        options,
        previous,
        title=copy_text("village_view.render_entry_body.text_05"),
    )


async def _preview(message, services, telegram_id, data, previous):
    """Show the village record changes before applying them."""
    if not data.get("reason"):
        await _input(
            message, services, telegram_id, data, "reason", copy_text("village_management._preview.text_01"), previous
        )
        return
    await services.village_admin.preview_change(
        telegram_id=telegram_id,
        village_id=data["village_id"],
        section=data["section"],
        entry_id=data["entry_id"],
        values=data["changes"],
        expected_revision=data["revision"],
    )
    body = (
        copy_text("village_management._preview.text_02")
        if data["changes"].get("delete")
        else _editor_text(data, full=True)
    )
    await _record_choices(
        message,
        services,
        telegram_id,
        "village_manage",
        {**data, "action": "save"},
        body + copy_text("village_management._preview.text_03"),
        [
            (copy_text("village_management._preview.text_04"), "save"),
            (copy_text("dossier_pages.dossier_page.text_01"), "editor"),
        ],
        previous,
        title=copy_text("village_management._editor.text_05"),
    )


async def choose_village_management(message, services, telegram_id, state, value):
    """Advance explicit editing actions without writing domain data before Save."""
    data = deepcopy(state.payload)
    require_village_admin(await services.identity.get_actor(telegram_id=telegram_id), data["village_id"])
    if value == "village":
        from .village_views import show_village_card  # pylint: disable=import-outside-toplevel

        await finish_review_input(services, telegram_id)
        await show_village_card(message, services, telegram_id, data["village_id"], private=True)
    elif value == "home":
        await _home(message, services, telegram_id, data["village_id"], state)
    elif value == "list":
        if data["section"] in {"profile", "treasury"}:
            await _home(message, services, telegram_id, data["village_id"], state)
        else:
            await _list(message, services, telegram_id, data, state)
    elif value == "editor":
        await _editor(message, services, telegram_id, data, state)
    elif value == "members":
        await _members(message, services, telegram_id, data, state)
    elif value == "files":
        from .attachments import show_gallery  # pylint: disable=import-outside-toplevel

        if data["changes"]:
            raise ApplicationValidationError(copy_text("village_management.choose_village_management.text_01"))
        await finish_review_input(services, telegram_id)
        await show_gallery(message, services, telegram_id, "building", data["entry_id"])
    elif value == "add_member":
        await _references(message, services, telegram_id, data, "members", "character", state)
    elif value == "reason":
        await _input(
            message, services, telegram_id, data, "reason", copy_text("village_management._preview.text_01"), state
        )
    elif value in ("preview", "delete"):
        if value == "delete":
            data["changes"] = {"delete": True}
        await _preview(message, services, telegram_id, data, state)
    elif data["action"] == "section":
        data["section"] = value
        if value in {"profile", "treasury"}:
            await _open_editor(message, services, telegram_id, data["village_id"], value, previous=state)
        else:
            await _list(message, services, telegram_id, data, state)
    elif data["action"] == "entry":
        if "offset" in value:
            await _list(message, services, telegram_id, data, state, value["offset"])
        else:
            await _open_editor(
                message, services, telegram_id, data["village_id"], data["section"], value["entry"], state
            )
    elif data["action"] == "field":
        field = value["field"]
        _, label, kind = next(spec for spec in FIELDS[data["section"]] if spec[0] == field)
        if kind in ENUMS:
            await _record_choices(
                message,
                services,
                telegram_id,
                "village_manage",
                {**data, "action": "value", "field": field},
                label,
                ENUMS[kind],
                state,
                title=copy_text("village_management.choose_village_management.text_03"),
            )
        elif kind in REFERENCE_KINDS:
            await _references(message, services, telegram_id, data, field, kind, state)
        else:
            prompt = (
                copy_text("village_management.choose_village_management.text_04")
                if kind == "map_cell"
                else label
                + copy_text("village_management.choose_village_management.text_05")
                + (copy_text("village_management.choose_village_management.text_06") if kind == "optional" else "")
            )
            await _input(message, services, telegram_id, data, field, prompt, state)
    elif data["action"] == "value":
        data["changes"][data["field"]] = value
        await _editor(message, services, telegram_id, data, state)
    elif data["action"] == "reference":
        if "offset" in value:
            await _references(
                message, services, telegram_id, data, data["field"], data["reference_kind"], state, value["offset"]
            )
        elif data["field"] == "members":
            data["member_id"] = value["selected"]
            data["member_names"][str(value["selected"])] = value["name"]
            await _input(
                message,
                services,
                telegram_id,
                data,
                "member_role",
                copy_text("village_management.choose_village_management.text_07"),
                state,
            )
        else:
            data["changes"][data["field"]] = value["selected"]
            data["names"][data["field"]] = value["name"]
            if data["field"] == "building_type_id":
                data["supports_members"] = value.get("code") == "operational"
                if not data["supports_members"] and _current(data).get("members"):
                    data["changes"]["members"] = []
            await _editor(message, services, telegram_id, data, state)
    elif data["action"] == "members":
        if "member_offset" in value:
            await _members(message, services, telegram_id, data, state, value["member_offset"])
            return
        data["member_id"] = value["member"]
        await _record_choices(
            message,
            services,
            telegram_id,
            "village_manage",
            {**data, "action": "member_action"},
            data["member_names"].get(str(value["member"]), copy_text("display_values.text_43")),
            [
                (copy_text("village_management.choose_village_management.text_09"), "role"),
                (copy_text("village_management.choose_village_management.text_10"), "remove"),
                (copy_text("dossier_pages.dossier_page.text_01"), "members"),
            ],
            state,
            title=copy_text("display_values.text_43"),
        )
    elif data["action"] == "member_action":
        if value == "remove":
            data["changes"]["members"] = [
                row for row in _current(data).get("members", []) if row["character_id"] != data["member_id"]
            ]
            await _members(message, services, telegram_id, data, state)
        else:
            await _input(
                message,
                services,
                telegram_id,
                data,
                "member_role",
                copy_text("village_management.choose_village_management.text_13"),
                state,
            )
    elif data["action"] == "save":
        key = sha256(f"{state.draft_id}:{data['revision']}:{data['section']}:{data['entry_id']}".encode()).hexdigest()
        await services.village_admin.save_change(
            telegram_id=telegram_id,
            village_id=data["village_id"],
            section=data["section"],
            entry_id=data["entry_id"],
            values=data["changes"],
            expected_revision=data["revision"],
            submission_key=key,
            reason=data["reason"],
        )
        await finish_review_input(services, telegram_id)
        with new_messages():
            await send(
                message,
                card(
                    copy_text("village_management.choose_village_management.text_14"),
                    copy_text("village_management.saved_section", section=SECTION_TITLES[data["section"]]),
                    icon=copy_text("icons.success"),
                ),
                [
                    [
                        (copy_text("village_view.village_buttons.text_05"), f"sw:vmanage:{data['village_id']}"),
                        (copy_text("village_management._home.text_02"), f"sw:village:{data['village_id']}:1"),
                    ]
                ],
            )


async def message_village_management(message, services, telegram_id, state, text):
    """Collect one typed field while retaining the editor and its original revision."""
    data = deepcopy(state.payload)
    require_village_admin(await services.identity.get_actor(telegram_id=telegram_id), data["village_id"])
    field = data["field"]
    if field == "reason":
        data["reason"] = text.strip()
        if not data["reason"] or len(data["reason"]) > 2000 or "\x00" in data["reason"]:
            raise ApplicationValidationError(copy_text("village_management.message_village_management.text_01"))
        if data["section"] == "treasury":
            data["changes"]["description"] = data["reason"]
        await _preview(message, services, telegram_id, data, state)
    elif field == "member_role":
        members = [dict(row) for row in _current(data).get("members", []) if row["character_id"] != data["member_id"]]
        members.append({"character_id": data["member_id"], "role": None if text.strip() == "—" else text.strip()})
        data["changes"]["members"] = members
        await _members(message, services, telegram_id, data, state)
    elif field == "map_cell":
        try:
            coordinates = (None, None) if text.strip() == "—" else tuple(int(value) for value in text.split())
            if len(coordinates) != 2 or any(value is not None and not 1 <= value <= 2**31 - 1 for value in coordinates):
                raise ValueError
        except ValueError as exc:
            raise ApplicationValidationError(
                copy_text("village_management.message_village_management.text_02")
            ) from exc
        data["changes"].update(map_x=coordinates[0], map_y=coordinates[1])
        await _editor(message, services, telegram_id, data, state)
    else:
        kind = next(spec[2] for spec in FIELDS[data["section"]] if spec[0] == field)
        if kind in {"integer", "money"}:
            try:
                value = int(text.strip())
            except ValueError as exc:
                raise ApplicationValidationError(copy_text("form_common.typed_value.text_01")) from exc
        else:
            value = None if kind == "optional" and text.strip() == "—" else text.strip()
        data["changes"][field] = value
        await _editor(message, services, telegram_id, data, state)
