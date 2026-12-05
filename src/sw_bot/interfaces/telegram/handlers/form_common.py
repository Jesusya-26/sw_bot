"""Shared labels, persistent form state, and catalog lookup controls."""

from copy import deepcopy
from decimal import Decimal, InvalidOperation

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.interfaces.telegram.controls import send as say
from sw_bot.interfaces.telegram.inventory_effects import InventoryEffectPresenter, compact_effect_blocks
from sw_bot.interfaces.telegram.presentation import PROFILE_LABELS, VALUE_LABELS
from sw_bot.interfaces.telegram.style import card
from sw_bot.interfaces.telegram.text import in_workspace
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.service import CATALOGS
from sw_bot.modules.conversations.service import character_form_kind
from sw_bot.modules.dossiers.editing import LABELS
from sw_bot.modules.workflow.target_puppets import target_puppet_preview

LABELS = {
    **LABELS,
    **PROFILE_LABELS,
    "rank_id": copy_text("dossier_view._overview.text_03"),
    "clan_id": copy_text("display_values.text_38"),
    "village_id": copy_text("dossier_view._overview.text_02"),
    "amount_ryo": copy_text("form_common.text_04"),
    "delta": copy_text("form_common.text_05"),
    "component": copy_text("form_common.text_06"),
    "action": copy_text("form_common.text_07"),
    "training_posts_delta": copy_text("form_common.text_08"),
    "initial_training_posts": copy_text("form_common.text_09"),
    "learning_status": copy_text("form_common.text_10"),
    "combat_technique_id": copy_text("form_common.text_11"),
    "social_technique_id": copy_text("form_common.text_12"),
    "is_basic": copy_text("form_common.text_13"),
    "kind": copy_text("style.text_06"),
    "balance_before_ryo": copy_text("form_common.text_15"),
    "balance_after_ryo": copy_text("form_common.text_16"),
    "character": copy_text("form_common.text_17"),
    "stat": copy_text("dossier_view._stat_line.text_01"),
    "class": copy_text("style.text_02"),
    "element": copy_text("fields.text_03"),
    "feature": copy_text("fields.text_04"),
    "technique": copy_text("presentation.text_43"),
    "technique_kind": copy_text("form_common.text_23"),
}


KIND_LABELS = {
    "inventory": copy_text("catalog_admin_ui.text_03"),
    "wallet": copy_text("form_changes.choose_change_kind.text_03"),
    "stat": copy_text("dossier_view._stat_line.text_01"),
    "reputation": copy_text("presentation.text_05"),
    "class": copy_text("style.text_02"),
    "element": copy_text("fields.text_03"),
    "feature": copy_text("fields.text_04"),
    "technique": copy_text("presentation.text_06"),
    "statistics": "Статистика",
}


OPTIONS = {
    "action": ("add", "remove"),
    "component": ("base", "bonus", "temporary"),
    "feature_type": ("unique_talent", "injury", "seal", "curse", "blessing", "title", "other"),
    "technique_kind": ("combat", "social"),
    "learning_status": ("known", "learning"),
    "status": ("active", "dead", "archived"),
}


DISPLAY = {
    **VALUE_LABELS,
    "add": copy_text("form_common.text_32"),
    "remove": copy_text("form_common.text_33"),
    "update": copy_text("inventory_effects.InventoryEffectPresenter.effect.text_02"),
    "grant": copy_text("form_common.text_35"),
    "progress": copy_text("form_common.text_36"),
    "combat": copy_text("presentation.text_28"),
    "social": copy_text("presentation.text_29"),
    "base": copy_text("display_values.text_23"),
    "bonus": copy_text("display_values.text_24"),
    "temporary": copy_text("display_values.text_25"),
    "talent": copy_text("display_values.text_20"),
    "skill": copy_text("form_common.text_43"),
    "chakra_control": copy_text("display_values.text_22"),
    "simple_chakra": copy_text("display_values.text_15"),
    "yin": copy_text("display_values.text_16"),
    "yang": copy_text("display_values.text_17"),
    "basic_element": copy_text("display_values.text_18"),
    "kekkei_genkai": copy_text("form_common.text_49"),
    **KIND_LABELS,
}

_EFFECT_REFERENCES = {
    "stat_type_id": ("stat", "stat"),
    "village_id": ("village", "village"),
    "class_id": ("class", "class"),
    "element_id": ("element", "element"),
    "combat_technique_id": ("combat", "technique"),
    "social_technique_id": ("social", "technique"),
}


def describe(value, depth=0):
    """Render one proposed game change using the current form labels."""
    if isinstance(value, dict):
        return "\n".join(
            f"{'  '*depth}{LABELS.get(key, key)}: {describe(item, depth + 1)}"
            for key, item in value.items()
            if not key.endswith("_id")
            and key not in {"created_at", "updated_at", "storage_key", "maintenance_cost_override"}
        )
    if isinstance(value, (list, tuple)):
        return "\n".join(describe(item, depth) for item in value) or copy_text(
            "inventory_effects.compact_effect_blocks.text_02"
        )
    if value is None:
        return copy_text("dossier_view._text.text_01")
    if isinstance(value, bool):
        return (
            copy_text("inventory_effects._value.text_02")
            if value
            else copy_text("inventory_effects.compact_effect_blocks.text_02")
        )
    return DISPLAY.get(str(value), str(value))


async def named_effect(services, telegram_id, effect):
    """Resolve labels through scoped services while keeping submission IDs unchanged."""
    owned_references = (
        ("character_class_id", "development", "class"),
        ("feature_id", "features", "feature"),
    )
    sections = tuple(section for field, section, _ in owned_references if effect.get(field) is not None)
    dossier = await services.character_queries.get_dossier(
        telegram_id=telegram_id, character_id=effect["character_id"], sections=sections
    )
    result = {"kind": effect["kind"], "character": dossier.name}
    if effect["kind"] == "statistics":
        counters = {
            "wins": "Победы",
            "losses": "Поражения",
            "draws": "Ничьи",
            "success_count": "Успешные миссии",
            "failure_count": "Проваленные миссии",
        }
        result.update({"kind": "Статистика", "Показатель": counters[effect["counter"]]})
        if effect.get("mission_rank"):
            result["Ранг миссии"] = effect["mission_rank"]
        return result
    for field, (catalog, label) in _EFFECT_REFERENCES.items():
        if effect.get(field) is not None:
            try:
                entry = await services.catalogs.get_entry(telegram_id=telegram_id, kind=catalog, entry_id=effect[field])
                result[label] = catalog_entry_label(catalog, entry)
                if field == "element_id" and effect.get("stage_code"):
                    stage = next(
                        (row["name"] for row in (entry.get("stages") or []) if row["code"] == effect["stage_code"]),
                        None,
                    )
                    if stage:
                        result["Стадия"] = stage
            except ApplicationValidationError:
                result[label] = copy_text("inventory_effects.InventoryEffectPresenter._catalog.text_01")
    for field, section, label in owned_references:
        if effect.get(field) is not None:
            rows = dossier.sections[section]
            if field == "character_class_id":
                rows = rows["classes"]
            match = next(((index, row) for index, row in enumerate(rows, 1) if row.get(field) == effect[field]), None)
            if match:
                index, row = match
                suffix = (
                    copy_text("form_common.named_effect.text_02", index=index)
                    if label == "class"
                    else copy_text("form_common.named_effect.text_03", index=index)
                )
                result[label] = f"{row['name']} · {suffix}"
            else:
                result[label] = copy_text("inventory_effects.InventoryEffectPresenter._catalog.text_01")
    hidden = {"kind", "stage_code", "expected_stage_code", "expected_balance_ryo"}
    result.update({key: value for key, value in effect.items() if not key.endswith("_id") and key not in hidden})
    return result


async def describe_effects(services, telegram_id, effects):
    """Build a readable list of request effects for confirmation."""
    inventory = await InventoryEffectPresenter.load(services, telegram_id, effects)
    blocks = [
        (
            effect.get("kind"),
            (
                await inventory.effect(effect)
                if effect.get("kind") == "inventory"
                else describe(await named_effect(services, telegram_id, effect))
            ),
        )
        for effect in effects
    ]
    return compact_effect_blocks(blocks)


async def effect_change_rows(services, telegram_id, changes):
    """Resolve labels and display values for the same reviewed changes on each surface."""
    rows = []
    inventory = await InventoryEffectPresenter.load(services, telegram_id, [change["effect"] for change in changes])
    for change in changes:
        effect = change["effect"]
        kind = effect.get("kind")
        if kind == "inventory":
            label = await inventory.effect(effect)
            before = await inventory.snapshot(change["before"], effect)
            after = await inventory.snapshot(change["after"], effect)
        elif kind == "puppet":
            label = change["label"]
            before, after = describe(change["before"]), change["after"]
        else:
            label = (
                LABELS.get(effect["field"], copy_text("dossier_view._overview.text_08"))
                if kind == "profile"
                else describe(await named_effect(services, telegram_id, effect))
            )
            before, after = describe(change["before"]), describe(change["after"])
        rows.append((kind, label, before, after))
    return rows


async def describe_effect_changes(services, telegram_id, changes):
    """Render the changes between before and after effect values."""
    blocks = [
        (
            kind,
            "\n".join(
                [
                    label,
                    copy_text("form_common.describe_effect_changes.text_01") + before,
                    copy_text("form_common.describe_effect_changes.text_02") + after,
                ]
            ).rstrip(),
        )
        for kind, label, before, after in await effect_change_rows(services, telegram_id, changes)
    ]
    return compact_effect_blocks(blocks)


def token(state, choice):
    """Encode a persisted conversation identifier and revision for callback validation."""
    return f"sw:f:{state.draft_id}:{state.revision}:{choice}"


async def state_set(services, telegram_id, step, payload, previous=None, *, prompt=None, title=None):
    """Persist a form step and retain the review queue for subsequent navigation.

    If a previous conversation was supplied, use its revision to reject a
    competing update. A prompt is scoped to its own step for safe resumption.
    """
    payload = dict(payload)
    if payload.get("_prompt", {}).get("step") != step:
        payload.pop("_prompt", None)
    if prompt is not None:
        payload["_prompt"] = {"step": step, "text": str(prompt), "title": title or "", "labels": []}
    current = previous or await services.conversations.get(telegram_id=telegram_id)
    if current and step != "review_queue":
        queue = current.payload if current.step == "review_queue" else current.payload.get("_review_queue")
        if queue:
            payload = {**payload, "_review_queue": deepcopy(queue)}
    expected_owner = (
        {"expected_draft_id": previous.draft_id}
        if previous and character_form_kind(previous.step, previous.payload)
        else {}
    )
    return await services.conversations.set(
        telegram_id=telegram_id,
        step=step,
        payload=payload,
        expected_revision=previous.revision if previous else None,
        **expected_owner,
    )


async def finish_review_input(services, telegram_id):
    """Close an editor while retaining the queue the reviewer came from."""
    current = await services.conversations.get(telegram_id=telegram_id)
    if current and current.step == "review_queue":
        return
    queue = current.payload.get("_review_queue") if current else None
    if queue:
        await services.conversations.set(telegram_id=telegram_id, step="review_queue", payload=deepcopy(queue))
    else:
        await services.conversations.clear(telegram_id=telegram_id)


async def finish_post_draft(services, telegram_id, state):
    """Close a submitted post and retire the unchanged draft it explicitly used."""
    await services.conversations.clear(
        telegram_id=telegram_id, previous=state, consumed_proposal=state.payload.get("_post_proposal_source")
    )


def review_input_controls(state_or_payload, *, back=None):
    """Return to an authorized review route and bind cancellation to known form revisions."""
    payload = getattr(state_or_payload, "payload", state_or_payload)
    cancel = "sw:reset"
    if hasattr(state_or_payload, "draft_id") and hasattr(state_or_payload, "revision"):
        cancel += f":{state_or_payload.draft_id}:{state_or_payload.revision}"
    request_id = payload.get("request_id")
    rows = []
    if payload.get("_has_proposal") or payload.get("_suspended_proposal"):
        rows.append([(copy_text("form_common.review_input_controls.text_01"), f"sw:changes:{payload['character_id']}")])
    if request_id is not None:
        rows.append(
            [
                (
                    copy_text("dossier_pages.dossier_page.text_01"),
                    back or payload.get("_return_to") or f"sw:review:{request_id}",
                )
            ]
        )
    elif payload.get("mission_id") is not None:
        rows.append([(copy_text("attachments._back.text_02"), f"sw:mission:{payload['mission_id']}")])
    elif payload.get("character_id") is not None:
        rows.append(
            [
                (
                    copy_text("application._route_callback.text_08"),
                    back or payload.get("_return_to") or f"sw:char:{payload['character_id']}",
                )
            ]
        )
    rows.append([(copy_text("application.on_message.text_20"), cancel)])
    return rows


async def choices(message, state, text, values, *, title=copy_text("form_common.choices.text_01")):
    """Attach the permitted answers to a form step's data."""
    await say(
        message,
        card(title, text),
        [[(label, token(state, str(index)))] for index, (label, _) in enumerate(values)] + review_input_controls(state),
    )


async def choose_state(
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
    catalog_lookup=None,
):
    """Save the permitted answers before sending the revision-bound keyboard.

    Confirmation screens retain their original choices so that the recipient
    picker can restore them without submitting the request.
    """
    # Keep dialogue content and its optimistic state revision explicit at this shared boundary.
    # pylint: disable=too-many-arguments,too-many-positional-arguments
    if step in {"post_confirm", "profile_confirm", "adjust_confirm"} or (
        step == "mission_choice" and payload.get("action") in {"join", "report_confirm"}
    ):
        payload = {**payload, "_confirmation": {"text": text, "values": list(values), "title": title}}
        text += copy_text("form_common.choose_state.text_02") + (
            ", ".join(payload.get("recipient_labels", []))
            if payload.get("recipient_user_ids") is not None
            else copy_text("form_common.choose_state.text_03")
        )
        values = [*values, (copy_text("form_common.choose_state.text_04"), {"notification_recipients": True})]
    payload = {
        **payload,
        "choices": [value for _, value in values],
        "_prompt": {
            "step": step,
            "text": str(text),
            "title": title,
            "labels": [label for label, _ in values],
            **({"catalog_lookup": catalog_lookup} if catalog_lookup else {}),
        },
    }
    state = await state_set(services, telegram_id, step, payload, previous)
    await choices(message, state, text, values, title=title)
    return state


async def lookup_choice(message, services, telegram_id, payload, kind, next_step, previous=None, query=""):
    """Load visible catalog matches and offer them at the requested continuation step."""
    # Existing form routes supply the catalog query and continuation state independently.
    # pylint: disable=too-many-arguments,too-many-positional-arguments
    show_villages = kind == "village" and in_workspace()
    effect = payload.get("effect", {})
    grant_target = (
        effect.get("character_id") if kind in {"combat", "social"} and effect.get("action") == "grant" else None
    )
    entries = await services.catalogs.search_entries(
        telegram_id=telegram_id,
        kind=kind,
        query=query,
        limit=50 if show_villages else 10,
        **({"subject_character_id": grant_target} if grant_target is not None else {}),
    )
    if kind == "village" and next_step == "village_view":
        actor = await services.identity.get_actor(telegram_id=telegram_id)
        if not actor.is_superadmin:
            entries = [row for row in entries if row["village_id"] in actor.admin_village_ids]
    key = CATALOGS[kind][1]
    values = [(catalog_entry_label(kind, row), row[key]) for row in entries]
    if not show_villages:
        values.append((copy_text("form_catalog_admin.show_entries.text_03"), {"search": kind, "next": next_step}))
    if payload.get("mode") == "status" and payload.get("field") in {"clan_id", "village_id"}:
        values.append((copy_text("form_common.lookup_choice.text_02"), None))
    text = copy_text("form_common.lookup_choice.text_03")
    if not entries:
        text = copy_text("form_common.lookup_choice.text_04")
    await choose_state(
        message,
        services,
        telegram_id,
        next_step,
        payload,
        text,
        values,
        previous,
        title=copy_text("style.text_16"),
        catalog_lookup={"kind": kind, "query": query},
    )


def catalog_entry_label(kind, entry):
    """Distinguish combat rank variants while retaining ordinary catalog names."""
    name = entry.get("name") or copy_text("review_checks._subject.text_04")
    return f"{name} [{entry['rank']}]" if kind == "combat" and entry.get("rank") else name


def typed_value(field, text):
    """Convert typed input to the selected field's supported representation."""
    if text.strip() == "—":
        return None
    if field in {
        "age",
        "amount_ryo",
        "training_posts_delta",
        "initial_training_posts",
        "rank_id",
        "clan_id",
        "village_id",
    }:
        try:
            return int(text.strip())
        except ValueError as exc:
            raise ApplicationValidationError(copy_text("form_common.typed_value.text_01")) from exc
    if field in {"height_cm", "weight_kg", "delta"}:
        try:
            value = Decimal(text.strip().replace(",", "."))
            if not value.is_finite():
                raise InvalidOperation
            return str(value)
        except InvalidOperation as exc:
            raise ApplicationValidationError(copy_text("form_common.typed_value.text_02")) from exc
    return text


async def _message_lookup_search(message, services, telegram_id, state, text):
    """Search the catalog using text entered in the lookup form."""
    data = deepcopy(state.payload)
    lookup = data["lookup"]
    await lookup_choice(message, services, telegram_id, data, lookup["search"], lookup["next"], state, text)


def describe_target_profile(snapshot):
    """Render the target proposal changes that are stored outside the game effects."""
    lines = [
        f"{LABELS.get(field, field)} · {describe(values['before'])} → {describe(values['after'])}"
        for field, values in snapshot.get("target_profile", {}).items()
    ]
    for puppet in snapshot.get("target_puppets", ()):
        change = target_puppet_preview(puppet)
        lines.append(f"{change['label']}\n{change['after']}")
    return "\n".join(lines)
