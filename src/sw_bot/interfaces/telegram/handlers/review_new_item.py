"""Review a complete new definition and its instance additions before one draft write."""

import re
from copy import deepcopy

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.interfaces.telegram.controls import send as say
from sw_bot.interfaces.telegram.item_definition_input import (
    definition_details,
    parse_item_definition,
    parse_item_improvements,
)
from sw_bot.interfaces.telegram.style import card
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.admin_contract import CHOICE_LABELS
from sw_bot.modules.catalogs.equipment_stats import parse_equipped_stat_modifiers
from sw_bot.modules.catalogs.item_proposals import normalize_proposal
from sw_bot.modules.dossiers.contracts import DossierSnapshot

from .form_common import choose_state, review_input_controls, state_set
from .review_reference_views import reference_matches, references

MOD_LABELS = {
    "craft": copy_text("item_proposal.mod.craft"),
    "technique": copy_text("item_proposal.mod.technique"),
    "seal": copy_text("item_proposal.mod.seal"),
    "poison": copy_text("item_proposal.mod.poison"),
    "enchantment": copy_text("item_proposal.mod.enchantment"),
    "damage": copy_text("item_proposal.mod.damage"),
    "custom": copy_text("item_proposal.mod.custom"),
    "other": copy_text("item_proposal.mod.other"),
}


async def _current(services, telegram_id, data):
    """Reload the pending dossier review and check that its revision still matches."""
    current = await services.moderation.get_review_card(telegram_id=telegram_id, request_id=data["request_id"])
    if current.version != data["version"] or current.request.status != "pending":
        raise ConflictError(copy_text("review_catalogs.reference_matches.text_01"))
    return current


async def start_new_item(message, services, telegram_id, state):
    """Open persistent text input without silently accepting the former partial proposal."""
    await _current(services, telegram_id, state.payload)
    changed = await state_set(
        services,
        telegram_id,
        "reference_item_definition",
        deepcopy(state.payload),
        state,
        prompt=copy_text("item_proposal.prompt"),
        title=copy_text("item_proposal.title"),
    )
    await say(
        message,
        card(
            copy_text("item_proposal.title"),
            copy_text("item_proposal.source", name=state.payload["reference"]["reference"])
            + "\n\n"
            + copy_text("item_proposal.prompt"),
        ),
        review_input_controls(changed, back=f"sw:refs:{state.payload['request_id']}:0"),
    )


async def message_new_item(message, services, telegram_id, state, text):
    """Validate all shared mechanics before asking about personal improvements."""
    current = await _current(services, telegram_id, state.payload)
    metadata = parse_item_definition(text)
    modifiers = metadata.get("equipped_stat_modifiers")
    if isinstance(modifiers, str):
        stats = await services.catalogs.search_entries(telegram_id=telegram_id, kind="stat", limit=50)
        try:
            entries = [re.sub(r"\s+([+-]?\d+)\s*$", r": \1", part.strip()) for part in modifiers.split(",")]
            metadata["equipped_stat_modifiers"] = parse_equipped_stat_modifiers(
                "\n".join(entries), [{"label": row["name"], "value": row["code"]} for row in stats]
            )
        except ValueError as exc:
            raise ApplicationValidationError(str(exc)) from exc
    normalize_proposal(metadata, owner_user_id=current.request.submitter_user_id)
    data = {**deepcopy(state.payload), "new_item_metadata": metadata}
    await _improvements(message, services, telegram_id, data, state)


def _indices(data):
    """Return the dossier item positions covered by the grouped definition choice."""
    return [int(path.split(".")[1]) for path in data["reference"].get("paths", [data["reference"]["path"]])]


def _details(data):
    """Ask for the shared definition of a new catalog item."""
    lines = []
    for index in _indices(data):
        item = data["snapshot"]["inventory"][index]
        patch = data.get("instance_updates", {}).get(str(index), {})
        mods = patch.get("modifications", item["modifications"])
        filling = patch.get("sealed_technique", item.get("sealed_technique"))
        lines.append(f"{index + 1}. {item['name']}")
        for row in mods:
            lines.append(f"• {row['name']} — {MOD_LABELS[row['modification_type']]}")
            if row.get("description") and row["description"] != row["name"]:
                lines.append("  " + row["description"])
            if row.get("author"):
                lines.append("  Автор: " + row["author"])
        if filling:
            reference = filling.get("technique") or {}
            lines.append("Запечатано: " + (reference.get("name") or "не указано"))
            operation = filling.get("sealing_technique") or {}
            lines.append("Техника запечатывания: " + (operation.get("name") or "не указана"))
        if not mods and not filling:
            lines.append(copy_text("item_proposal.mods_absent"))
    return "\n".join(lines)


async def _improvements(message, services, telegram_id, data, previous):
    """Open the editor for the selected item's instance-specific improvements."""
    await choose_state(
        message,
        services,
        telegram_id,
        "reference_item_improvements",
        data,
        copy_text("item_proposal.review_mods", details=_details(data)),
        [
            (copy_text("item_proposal.keep_mods"), {"keep": True}),
            (copy_text("item_proposal.edit_mods"), {"edit": True}),
            (copy_text("item_proposal.no_mods"), {"clear": True}),
            (copy_text("review_catalogs.reference_matches.text_12"), {"back": True}),
        ],
        previous,
        title=copy_text("item_proposal.title"),
    )


async def choose_new_item(message, services, telegram_id, state, value):
    """Keep the definition and additions in the persistent form until final confirmation."""
    await _current(services, telegram_id, state.payload)
    if value.get("back"):
        await reference_matches(message, services, telegram_id, state.payload, previous=state)
    elif value.get("edit") or "edit_index" in value:
        data = deepcopy(state.payload)
        if value.get("edit") and len(_indices(data)) > 1:
            await choose_state(
                message,
                services,
                telegram_id,
                "reference_item_improvements",
                data,
                copy_text("item_proposal.choose_instance"),
                [
                    (f"{index + 1}. {data['snapshot']['inventory'][index]['name']}", {"edit_index": index})
                    for index in _indices(data)
                ]
                + [(copy_text("review_catalogs.reference_matches.text_12"), {"back": True})],
                state,
                title=copy_text("item_proposal.edit_mods"),
            )
            return
        selected = value.get("edit_index", _indices(data)[0])
        if selected not in _indices(data):
            raise ConflictError(copy_text("review_catalogs.reference_matches.text_02"))
        data["edit_indices"] = [selected]
        changed = await state_set(
            services,
            telegram_id,
            "reference_item_modifications",
            data,
            state,
            prompt=copy_text("item_proposal.mod_prompt"),
            title=copy_text("item_proposal.edit_mods"),
        )
        await say(
            message,
            card(copy_text("item_proposal.edit_mods"), copy_text("item_proposal.mod_prompt")),
            review_input_controls(changed, back=f"sw:refs:{state.payload['request_id']}:0"),
        )
    elif value.get("confirm"):
        data = state.payload
        await services.catalogs.confirm_entries(
            telegram_id=telegram_id,
            request_id=data["request_id"],
            paths=data["reference"].get("paths", [data["reference"]["path"]]),
            expected_version=data["version"],
            create_new=True,
            metadata=data["new_item_metadata"],
            instance_updates=data.get("instance_updates"),
        )
        await references(message, services, telegram_id, data["request_id"], previous=state, kind=data.get("kind"))
    else:
        data = deepcopy(state.payload)
        if value.get("clear"):
            data["instance_updates"] = {
                str(index): {"modifications": [], "sealed_technique": None} for index in _indices(data)
            }
        await _confirmation(message, services, telegram_id, data, state)


async def message_item_modifications(message, services, telegram_id, state, text):
    """Parse and stage modifications for one inventory instance in the review."""
    current = await _current(services, telegram_id, state.payload)
    data = deepcopy(state.payload)
    update = parse_item_improvements(text)
    payload = DossierSnapshot.from_dict(current.snapshot).as_v2().to_dict()
    data.setdefault("instance_updates", {})
    for index, previous in data["instance_updates"].items():
        payload["inventory"][int(index)].update(deepcopy(previous))
    for index in data.get("edit_indices", _indices(data)):
        patch = deepcopy(update)
        note = patch.pop("owner_note", None)
        if note:
            description = payload["inventory"][index].get("description") or ""
            description = re.sub(r"(?im)^Владелец(?: запечатанной)? техники:.*$", "", description)
            patch["description"] = description + "\n" + note
        payload["inventory"][index].update(patch)
        data["instance_updates"][str(index)] = patch
    DossierSnapshot.from_dict(payload)
    data["snapshot"] = payload
    await _improvements(message, services, telegram_id, data, state)


async def _confirmation(message, services, telegram_id, data, previous):
    """Show the shared definition and instance updates before saving the review."""
    current = await _current(services, telegram_id, data)
    definition = normalize_proposal(data["new_item_metadata"], owner_user_id=current.request.submitter_user_id)
    fields = definition["fields"]
    summary = copy_text(
        "item_proposal.summary",
        name=fields["name"],
        kind=CHOICE_LABELS[fields["catalog_kind"]],
        category=CHOICE_LABELS[fields["category"]],
        weight=fields["weight"],
        wearable="да" if fields["is_wearable"] else "нет",
        container="да" if fields["is_container"] else "нет",
        capacity=fields["capacity"] or "—",
        description=fields["description"],
    )
    # The full supplied rules remain visible before the shared definition is confirmed.
    summary += "\n\n" + definition_details(data["new_item_metadata"]) + "\n\n" + _details(data)
    await choose_state(
        message,
        services,
        telegram_id,
        "reference_item_improvements",
        data,
        summary,
        [
            (copy_text("item_proposal.confirm"), {"confirm": True}),
            (copy_text("item_proposal.edit_mods"), {"edit": True}),
            (copy_text("review_catalogs.reference_matches.text_12"), {"back": True}),
        ],
        previous,
        title=copy_text("item_proposal.title"),
    )
