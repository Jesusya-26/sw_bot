"""Grouped catalog editing with explicit previews and persistent form revisions."""

import json
from copy import deepcopy
from decimal import Decimal, InvalidOperation

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.interfaces.telegram.controls import send as say
from sw_bot.interfaces.telegram.dossier_view import render_dossier_category
from sw_bot.interfaces.telegram.presentation import render_section
from sw_bot.interfaces.telegram.style import BlockText, card
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.equipment_stats import format_equipped_stat_modifiers, parse_equipped_stat_modifiers
from sw_bot.modules.catalogs.reference_labels import reference_labels
from sw_bot.modules.catalogs.stage_text import format_stage_text, parse_stage_text

from .catalog_admin_ui import KIND_TITLES, PAGE_SIZE, require_admin, screen, value_text
from .form_common import state_set

# Adapter entry points keep the message, services, trusted actor, and dialogue arguments explicit.
# pylint: disable=too-many-arguments,too-many-positional-arguments


def value_at(values, path):
    """Read a catalog field or nested definition value by its form path."""
    current = values
    for part in path.split("."):
        current = current.get(part) if isinstance(current, dict) else None
    return current


def set_value(values, path, value):
    """Write a value into a catalog definition using its form path."""
    current = values
    parts = path.split(".")
    for part in parts[:-1]:
        if current.get(part) is None:
            current[part] = {}
        current = current[part]
    current[parts[-1]] = value
    if path == "fields.maintenance_chakra_cost":
        current["maintenance_cost_override"] = value
    elif path == "fields.activation_chakra_cost":
        current["activation_cost_override"] = value


async def show_catalogs(message, services, telegram_id, previous=None):
    """List the catalog kinds available to the administrator."""
    await require_admin(services, telegram_id)
    values = [(label, {"action": "list", "kind": kind}) for kind, label in KIND_TITLES.items()]
    batches = await services.catalog_admin.latest_batches(telegram_id=telegram_id, limit=5)
    if batches:
        values.append((copy_text("form_catalog_admin.show_catalogs.text_01"), {"action": "batch_recent"}))
    await screen(
        message,
        services,
        telegram_id,
        {},
        copy_text("review_checks._category.text_01"),
        copy_text("form_catalog_admin.show_catalogs.text_03"),
        values,
        previous,
    )


async def show_entries(message, services, telegram_id, payload, previous=None, *, query="", offset=0):
    """Render one page of entries in a catalog, optionally filtered by search text."""
    kind = payload["kind"]
    result = await services.catalog_admin.search_entries(
        telegram_id=telegram_id,
        kind=kind,
        query=query,
        offset=offset,
        limit=PAGE_SIZE,
    )
    data = {"kind": kind, "query": query, "offset": offset}
    values = [(row["name"][:80], {"action": "open", "entry_id": row["entry_id"]}) for row in result["entries"]]
    if offset:
        values.append(
            (
                copy_text("form_catalog_admin.show_entries.text_01"),
                {"action": "page", "offset": max(0, offset - PAGE_SIZE)},
            )
        )
    if result["has_more"]:
        values.append(
            (copy_text("form_catalog_admin.show_entries.text_02"), {"action": "page", "offset": offset + PAGE_SIZE})
        )
    values.extend(
        [
            (copy_text("form_catalog_admin.show_entries.text_03"), {"action": "search"}),
            (copy_text("form_catalog_admin.show_entries.text_04"), {"action": "new"}),
            (copy_text("form_catalog_admin.show_entries.text_05"), {"action": "batch_source"}),
            (copy_text("form_catalog_admin.show_entries.text_06"), {"action": "catalogs"}),
        ]
    )
    body = (copy_text("form_catalog_admin.show_entries.text_07", query=query) if query else "") + (
        copy_text("form_catalog_admin.show_entries.text_08")
        if result["entries"]
        else copy_text("form_catalog_admin.show_entries.text_09")
    )
    await screen(message, services, telegram_id, data, KIND_TITLES[kind], body, values, previous)


async def field_specs(services, telegram_id, kind, *records):
    """Return the editable field definitions for the current catalog record."""
    specs = await services.catalog_admin.describe_fields(telegram_id=telegram_id, kind=kind)
    if not records or not any(spec.get("reference_kind") for spec in specs):
        return specs
    names = await reference_labels(services.catalogs, telegram_id, specs, *records)
    return [{**spec, "reference_labels": names.get(spec["path"], {})} for spec in specs]


def render_values(values, specs):
    """Render the selected catalog fields using their form labels."""
    return "\n".join(f"{spec['label']}: {display_value(spec, value_at(values, spec['path']))}" for spec in specs)


def display_value(spec, value):
    """Format a catalog field using its applicable labels or reference value."""
    if spec["type"] == "stage_text":
        return format_stage_text(value) or copy_text("form_catalog_admin.display_value.text_01")
    if spec["type"] == "equipment_stats":
        return format_equipped_stat_modifiers(value, spec.get("stat_choices", []))
    if spec["type"] == "reference" and value is not None:
        return spec.get("reference_labels", {}).get(str(value), "Название недоступно")
    return next(
        (choice["label"] for choice in spec.get("choices", []) if choice["value"] == value),
        value_text(value, spec.get("path")),
    )


def item_summary(values, specs):
    """Summarize an item definition and its relevant game properties."""
    paths = {
        "fields.code",
        "fields.owner_user_id",
        "fields.category",
        "fields.weight",
        "fields.price_ryo",
        "fields.pack_size",
        "fields.is_container",
        "fields.is_wearable",
        "fields.equipment_group",
        "fields.is_artifact",
        "fields.is_active",
        "fields.weapon_class",
        "fields.armor_points",
        "fields.is_chakra_conductive",
        "fields.base_template_id",
        "fields.modifier_template_id",
        "fields.modifier_kind",
        "fields.equipped_stat_modifiers",
    }
    meaningful = [spec for spec in specs if spec["path"] in paths and value_at(values, spec["path"]) is not None]
    lines = [render_values(values, meaningful)] if meaningful else []
    for path, label in (
        ("container_profile", copy_text("form_catalog_admin.item_summary.text_01")),
        ("puppet_component_profile", copy_text("form_catalog_admin.item_summary.text_02")),
    ):
        lines.append(
            f"{label}: "
            + (
                copy_text("form_catalog_admin.item_summary.text_03")
                if values.get(path) is not None
                else copy_text("form_catalog_admin.item_summary.text_04")
            )
        )
    description = value_at(values, "fields.description")
    if description:
        lines.append(
            copy_text("form_catalog_admin.item_summary.text_05")
            + (description[:300] + "…" if len(description) > 300 else description)
        )
    return "\n".join(lines) + copy_text("form_catalog_admin.item_summary.text_06")


def record_summary(values, specs):
    """Render the current record summary for the selected catalog kind."""
    hidden = {"fields.name", "fields.code", "fields.source_url", "fields.source_sha256", "fields.description"}
    details = [
        spec
        for spec in specs
        if spec["path"] not in hidden and spec["type"] != "json" and value_at(values, spec["path"]) is not None
    ]
    lines = [render_values(values, details)] if details else []
    for spec in specs:
        value = value_at(values, spec["path"])
        if spec["type"] == "json" and value:
            details = (
                copy_text("form_catalog_admin.record_summary.text_01", value=len(value))
                if isinstance(value, (list, dict))
                else copy_text("form_catalog_admin.record_summary.text_02")
            )
            lines.append(f"{spec['label']}: {details}")
    description = value_at(values, "fields.description")
    if description:
        lines.append(
            copy_text("form_catalog_admin.item_summary.text_05")
            + (description[:300] + "…" if len(description) > 300 else description)
        )
    return "\n".join(lines) + copy_text("form_catalog_admin.item_summary.text_06")


def merge_values(before, patch):
    """Combine the edited field values with the working catalog definition."""
    merged = deepcopy(before)
    for group, value in patch.items():
        merged[group] = {**(merged.get(group) or {}), **value} if isinstance(value, dict) else value
    return merged


async def show_card(message, services, telegram_id, data, previous=None):
    """Show one catalog entry with its applicable editing and navigation actions."""
    specs = await field_specs(services, telegram_id, data["kind"], data["values"])
    groups = list(dict.fromkeys(spec["group"] for spec in specs))
    values = [(group, {"action": "group", "group": group, "page": 0}) for group in groups]
    if "batch_entry_index" in data:
        values += [
            (copy_text("form_catalog_admin.show_card.text_01"), {"action": "batch_stage"}),
            (
                copy_text("form_catalog_admin.show_card.text_02"),
                {"action": "batch_page", "offset": data.get("batch_offset", 0)},
            ),
        ]
    else:
        values += [
            (copy_text("form_catalog_admin.show_card.text_03"), {"action": "preview"}),
            (copy_text("form_catalog_admin.show_card.text_04"), {"action": "list"}),
        ]
    name = value_at(data["values"], "fields.name") or copy_text("form_catalog_admin.show_card.text_05")
    if data["kind"] in {"combat", "social"}:
        fields = data["values"].get("fields") or {}
        technique = {**fields, "kind": data["kind"]}
        control = fields.get("chakra_control_stat_id")
        if control is not None:
            spec = next((row for row in specs if row["path"] == "fields.chakra_control_stat_id"), {})
            technique["chakra_control_name"] = spec.get("reference_labels", {}).get(str(control))
        try:
            rendered = render_dossier_category(data["kind"], {"techniques": [technique]})
        except ValueError:
            # Intermediate form values remain inspectable; saving still validates the definition.
            rendered = render_section("techniques", [technique])
        body = BlockText("", rendered.blocks)
    else:
        body = item_summary(data["values"], specs) if data["kind"] == "item" else record_summary(data["values"], specs)
    if data.get("entry_id"):
        body = card(copy_text("form_catalog_admin.show_card.text_06", value=data.get("usage_count", 0)), body)
    await screen(message, services, telegram_id, data, name, body, values, previous)


async def show_group(message, services, telegram_id, data, group, page=0, previous=None):
    """List editable fields in one group of the catalog form."""
    definitions = await field_specs(services, telegram_id, data["kind"], data["values"])
    specs = [spec for spec in definitions if spec["group"] == group]
    fields = specs[page : page + PAGE_SIZE]
    values = [(spec["label"], {"action": "field", "path": spec["path"]}) for spec in fields if not spec.get("readonly")]
    if page:
        values.append(
            (
                copy_text("form_catalog_admin.show_group.text_01"),
                {"action": "group", "group": group, "page": page - PAGE_SIZE},
            )
        )
    if page + PAGE_SIZE < len(specs):
        values.append(
            (
                copy_text("form_catalog_admin.show_group.text_02"),
                {"action": "group", "group": group, "page": page + PAGE_SIZE},
            )
        )
    profile = specs[0]["path"].split(".")[0] if specs else "fields"
    if profile != "fields":
        if data["values"].get(profile) is None:
            values.insert(
                0,
                (
                    copy_text("form_catalog_admin.show_group.text_03"),
                    {"action": "profile", "profile": profile, "enabled": True},
                ),
            )
        else:
            values.append(
                (
                    copy_text("form_catalog_admin.show_group.text_04"),
                    {"action": "profile", "profile": profile, "enabled": False},
                )
            )
    values.append((copy_text("form_catalog_admin.show_group.text_05"), {"action": "card"}))
    await screen(
        message,
        services,
        telegram_id,
        {**data, "group": group, "group_page": page},
        group,
        render_values(data["values"], fields) + copy_text("form_catalog_admin.show_group.text_06"),
        values,
        previous,
    )


async def show_field(message, services, telegram_id, data, path, previous, *, page=0):
    """Open a field editor, choosing between typed input and lookup options."""
    specs = await field_specs(services, telegram_id, data["kind"], data["values"])
    spec = next((item for item in specs if item["path"] == path), None)
    if spec is None:
        raise ApplicationValidationError(copy_text("form_catalog_admin.show_field.text_01"))
    if spec.get("readonly"):
        raise ApplicationValidationError(copy_text("form_catalog_admin.show_field.text_02"))
    data = {**data, "field": path}
    body = copy_text("form_catalog_admin.show_field.text_03", value=display_value(spec, value_at(data["values"], path)))
    if path == "fields.is_wearable":
        body += "\n\n" + copy_text("equipment.catalog.wearable_hint")
    elif path == "fields.equipment_group":
        body += "\n\n" + copy_text("equipment.catalog.group_hint")
    options = spec.get("choices", [])
    values = [
        (choice["label"], {"action": "value", "value": choice["value"]}) for choice in options[page : page + PAGE_SIZE]
    ]
    if page:
        values.append(
            (
                copy_text("form_catalog_admin.show_field.text_04"),
                {"action": "field", "path": path, "page": page - PAGE_SIZE},
            )
        )
    if page + PAGE_SIZE < len(options):
        values.append(
            (
                copy_text("form_catalog_admin.show_field.text_05"),
                {"action": "field", "path": path, "page": page + PAGE_SIZE},
            )
        )
    if spec["type"] == "boolean" and not values:
        values = [
            (copy_text("fields.choices_for.text_01"), {"action": "value", "value": True}),
            (copy_text("fields.choices_for.text_03"), {"action": "value", "value": False}),
        ]
    if spec["nullable"]:
        label = (
            copy_text("form_catalog_admin.show_field.text_08")
            if spec["type"] == "equipment_stats"
            else (
                copy_text("form_catalog_admin.show_field.text_09")
                if path == "fields.maintenance_chakra_cost"
                else copy_text("form_catalog_admin.show_field.text_10")
            )
        )
        values.append((label, {"action": "value", "value": None}))
    values.append(
        (
            copy_text("form_catalog_admin.show_field.text_11"),
            {"action": "group", "group": data["group"], "page": data.get("group_page", 0)},
        )
    )
    if spec["type"] in {"enum", "boolean"}:
        await screen(
            message,
            services,
            telegram_id,
            data,
            spec["label"],
            body + copy_text("form_catalog_admin.show_field.text_12"),
            values,
            previous,
        )
        return
    body += {
        "decimal": copy_text("form_catalog_admin.show_field.text_13"),
        "integer": copy_text("form_catalog_admin.show_field.text_14"),
        "json": copy_text("form_catalog_admin.show_field.text_15"),
        "reference": copy_text("form_catalog_admin.show_field.text_16"),
        "stage_text": copy_text("form_catalog_admin.show_field.text_17"),
        "equipment_stats": (copy_text("form_catalog_admin.show_field.text_18")),
    }.get(spec["type"], copy_text("dialog.DossierEditor._prompt.text_06"))
    await screen(
        message, services, telegram_id, data, spec["label"], body, values, previous, step="catalog_admin_value"
    )


async def show_preview(message, services, telegram_id, data, previous):
    """Show the catalog definition changes before the administrator saves them."""
    if not data.get("entry_id") and data["kind"] in {"combat", "social"}:
        data["values"]["fields"]["access_reviewed"] = True
    preview = await services.catalog_admin.preview_entry(
        telegram_id=telegram_id,
        kind=data["kind"],
        values=data["values"],
        entry_id=data.get("entry_id"),
        expected_revision=data.get("expected_revision"),
    )
    specs = await field_specs(services, telegram_id, data["kind"], preview.get("before"), preview.get("after"))
    labels = {spec["path"]: spec["label"] for spec in specs}
    by_path = {spec["path"]: spec for spec in specs}
    body = "\n\n".join(
        copy_text(
            "form_catalog_admin.show_preview.text_01",
            value=labels.get(change["path"], change["path"]),
            value_2=display_value(by_path.get(change["path"], {"type": "text"}), change["before"]),
            value_3=display_value(by_path.get(change["path"], {"type": "text"}), change["after"]),
        )
        for change in preview["changes"]
        if change["path"] in by_path
    ) or copy_text("form_catalog_admin.show_preview.text_02")
    if preview.get("usage_count"):
        body = copy_text("form_catalog_admin.show_preview.text_03", usage_count=preview["usage_count"]) + body
    if preview["issues"]:
        body += copy_text("form_catalog_admin.show_preview.text_04") + "\n".join(preview["issues"])
    else:
        # Retain reviewed generated codes and defaults so save uses the exact displayed definition.
        data = {**data, "values": preview["after"]}
    values = [] if preview["issues"] else [(copy_text("form_catalog_admin.show_preview.text_05"), {"action": "save"})]
    values.append((copy_text("form_catalog_admin.show_group.text_05"), {"action": "card"}))
    await screen(
        message,
        services,
        telegram_id,
        data,
        copy_text("form_catalog_admin.show_preview.text_07"),
        body,
        values,
        previous,
    )


async def choose_catalog_admin(message, services, telegram_id, state, value):
    # Each transition keeps authority in services and an optimistic revision in the form.
    # pylint: disable=too-many-branches,too-many-statements
    """Dispatch a persisted catalog form choice to its current editing step."""
    await require_admin(services, telegram_id)
    data = deepcopy(state.payload)
    action = value["action"]
    if action == "catalogs":
        await show_catalogs(message, services, telegram_id, state)
    elif action in {"list", "page"}:
        data["kind"] = value.get("kind", data.get("kind"))
        await show_entries(
            message, services, telegram_id, data, state, query=data.get("query", ""), offset=value.get("offset", 0)
        )
    elif action == "search":
        current = await state_set(services, telegram_id, "catalog_admin_search", {**data, "choices": []}, state)
        from .form_common import review_input_controls  # pylint: disable=import-outside-toplevel

        await say(
            message,
            card(
                copy_text("form_catalog_admin.choose_catalog_admin.text_01"),
                copy_text("form_catalog_admin.choose_catalog_admin.text_02"),
            ),
            [[(copy_text("dossier_pages.dossier_page.text_01"), "sw:catalog:" + data["kind"])]]
            + review_input_controls(current),
        )
    elif action in {"open", "new"}:
        if action == "open":
            entry = await services.catalog_admin.get_entry(
                telegram_id=telegram_id,
                kind=data["kind"],
                entry_id=value["entry_id"],
            )
            data = {**data, **entry, "expected_revision": entry["revision"]}
        else:
            data = {"kind": data["kind"], "values": {"fields": {}}}
            if data["kind"] == "item":
                data["values"].update(container_profile=None, puppet_component_profile=None)
        await show_card(message, services, telegram_id, data, state)
    elif action == "card":
        await show_card(message, services, telegram_id, data, state)
    elif action == "group":
        await show_group(message, services, telegram_id, data, value["group"], value.get("page", 0), state)
    elif action == "field":
        await show_field(message, services, telegram_id, data, value["path"], state, page=value.get("page", 0))
    elif action == "profile":
        data["values"][value["profile"]] = {} if value["enabled"] else None
        await show_group(message, services, telegram_id, data, data["group"], previous=state)
    elif action == "value":
        set_value(data["values"], data["field"], value["value"])
        await show_group(message, services, telegram_id, data, data["group"], data.get("group_page", 0), state)
    elif action == "preview":
        await show_preview(message, services, telegram_id, data, state)
    elif action == "save":
        claimed = await state_set(services, telegram_id, "catalog_admin", {**data, "choices": []}, state)
        try:
            entry = await services.catalog_admin.save_entry(
                telegram_id=telegram_id,
                kind=data["kind"],
                values=data["values"],
                entry_id=data.get("entry_id"),
                expected_revision=data.get("expected_revision"),
            )
        except ApplicationValidationError:
            await show_card(message, services, telegram_id, data, claimed)
            raise
        await show_card(
            message, services, telegram_id, {**data, **entry, "expected_revision": entry["revision"]}, claimed
        )
    elif action == "batch_edit":
        batch = await services.catalog_admin.get_batch(telegram_id=telegram_id, batch_id=data["batch_id"])
        if batch["version"] != data["batch_version"]:
            from sw_bot.application.errors import ConflictError  # pylint: disable=import-outside-toplevel

            raise ConflictError(copy_text("form_catalog_admin.choose_catalog_admin.text_04"))
        entry = next(row for row in batch["entries"] if row["index"] == value["index"])
        data.update(values=deepcopy(entry["values"]), batch_entry_index=entry["index"])
        if isinstance(entry.get("entry_id"), int) and not isinstance(entry["entry_id"], bool) and entry["entry_id"] > 0:
            current = await services.catalog_admin.get_entry(
                telegram_id=telegram_id,
                kind=data["kind"],
                entry_id=entry["entry_id"],
            )
            data["values"] = merge_values(current["values"], data["values"])
        await show_card(message, services, telegram_id, data, state)
    elif action == "batch_stage":
        batch = await services.catalog_admin.update_batch_entry(
            telegram_id=telegram_id,
            batch_id=data["batch_id"],
            index=data["batch_entry_index"],
            values=data["values"],
            expected_version=data["batch_version"],
        )
        from .form_catalog_batches import show_batch  # pylint: disable=import-outside-toplevel

        await show_batch(message, services, telegram_id, data, batch, state, offset=data.get("batch_offset", 0))
    elif action.startswith("batch_"):
        from .form_catalog_batches import choose_batch  # pylint: disable=import-outside-toplevel

        await choose_batch(message, services, telegram_id, state, value)
    else:
        raise ApplicationValidationError(copy_text("form_catalog_admin.choose_catalog_admin.text_05"))


async def message_catalog_search(message, services, telegram_id, state, text):
    """Use the entered text to search the catalog currently open in the form."""
    await require_admin(services, telegram_id)
    await show_entries(message, services, telegram_id, state.payload, state, query=text.strip())


async def message_catalog_value(message, services, telegram_id, state, text):
    """Validate and store the value entered for the selected catalog field."""
    await require_admin(services, telegram_id)
    data = deepcopy(state.payload)
    spec = next(
        item for item in await field_specs(services, telegram_id, data["kind"]) if item["path"] == data["field"]
    )
    try:
        if spec["type"] == "integer":
            value = int(text.strip())
        elif spec["type"] == "decimal":
            number = Decimal(text.strip().replace(",", "."))
            if not number.is_finite():
                raise ValueError
            value = str(number)
        elif spec["type"] in {"json", "owner_users"}:
            value = json.loads(text, parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
        elif spec["type"] == "equipment_stats":
            value = parse_equipped_stat_modifiers(text, spec.get("stat_choices", []))
        elif spec["type"] == "stage_text":
            value = parse_stage_text(text, value_at(data["values"], data["field"]))
        elif spec["type"] == "reference":
            await reference_choices(message, services, telegram_id, data, spec, text, state)
            return
        else:
            value = text
    except (ValueError, InvalidOperation) as exc:
        raise ApplicationValidationError(copy_text("form_catalog_admin.message_catalog_value.text_01")) from exc
    set_value(data["values"], data["field"], value)
    await show_group(message, services, telegram_id, data, data["group"], data.get("group_page", 0), state)


async def reference_choices(message, services, telegram_id, data, spec, text, state):
    """Load named catalog options for a reference-valued field."""
    kind = spec.get("reference_kind") or ("author" if spec["path"].endswith("author_character_id") else "item")
    entries = await services.catalogs.search_entries(telegram_id=telegram_id, kind=kind, query=text, limit=6)
    values = [
        (row["name"][:80], {"action": "value", "value": next(row[key] for key in row if key.endswith("_id"))})
        for row in entries
    ]
    values.append(
        (
            copy_text("form_catalog_admin.show_field.text_11"),
            {"action": "group", "group": data["group"], "page": data.get("group_page", 0)},
        )
    )
    await screen(
        message,
        services,
        telegram_id,
        data,
        spec["label"],
        (
            copy_text("form_catalog_admin.reference_choices.text_02")
            if entries
            else copy_text("form_catalog_admin.reference_choices.text_03")
        ),
        values,
        state,
    )


async def handle_catalog_admin_callback(message, services, telegram_id, action, parts):
    """Route catalog administration callbacks to their appropriate screens."""
    if action != "catalog" or len(parts) > 1:
        return False
    await require_admin(services, telegram_id)
    if not parts:
        await show_catalogs(message, services, telegram_id)
    elif parts[0] in KIND_TITLES:
        await show_entries(message, services, telegram_id, {"kind": parts[0]})
    else:
        return False
    return True
