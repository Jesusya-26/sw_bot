"""Explain catalog definitions and confirm explicit, revision-bound reference choices."""

from copy import deepcopy
from decimal import Decimal, InvalidOperation

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.interfaces.telegram.controls import send as say
from sw_bot.interfaces.telegram.style import card as message_card
from sw_bot.messages import text as copy_text

from .form_common import DISPLAY, choose_state, finish_review_input, review_input_controls, state_set
from .form_review import review_card
from .review_new_item import start_new_item
from .review_new_technique import start_new_technique
from .review_reference_views import (
    catalog_label,
    confirm_reference,
    excerpt,
    projectile_factor_gap,
    reference_identity,
    reference_locations,
    reference_matches,
    references,
)


async def _choice_reference(message, services, telegram_id, state, value):
    """Open the review screen for the chosen unresolved reference."""
    data = deepcopy(state.payload)
    if value.get("review"):
        await finish_review_input(services, telegram_id)
        await review_card(message, services, telegram_id, data["request_id"])
    elif "page" in value or "show_all" in value or ("kind" in value and "path" not in value) or value.get("sections"):
        await references(
            message,
            services,
            telegram_id,
            data["request_id"],
            value.get("page", 0),
            show_all=value.get("show_all", data.get("show_all", False)),
            previous=state,
            kind=None if value.get("sections") else value.get("kind", data.get("kind")),
        )
    else:
        await reference_matches(message, services, telegram_id, {**data, "reference": value}, previous=state)


async def _choice_reference_match(message, services, telegram_id, state, value):
    """Apply a selected catalog match or open the new-definition form."""
    data = deepcopy(state.payload)
    if value.get("back"):
        await references(
            message,
            services,
            telegram_id,
            data["request_id"],
            data.get("page", 0),
            show_all=data.get("show_all", False),
            previous=state,
            kind=data.get("kind"),
        )
    elif value.get("projectile_factor"):
        ref = data["reference"]
        if not projectile_factor_gap(ref) or not (ref.get("resolution") or {}).get("create_new"):
            raise ApplicationValidationError(copy_text("review_catalogs._choice_reference_match.text_01"))
        card = await services.moderation.get_review_card(telegram_id=telegram_id, request_id=data["request_id"])
        if card.version != data["version"]:
            raise ConflictError(copy_text("review_catalogs.reference_matches.text_01"))
        refs = await services.catalogs.list_references(telegram_id=telegram_id, request_id=data["request_id"])
        data["reference"] = {
            **ref,
            "paths": [
                row["path"]
                for row in refs
                if reference_identity(row) == reference_identity(ref) and row.get("resolution") == ref["resolution"]
            ],
        }
        changed = await state_set(services, telegram_id, "reference_projectile_factor", data, state)
        await say(
            message,
            message_card(
                copy_text("review_catalogs.reference_matches.text_11"),
                copy_text("review_catalogs._choice_reference_match.text_04"),
            ),
            review_input_controls(changed, back=f"sw:refs:{data['request_id']}:0"),
        )
    elif value.get("search"):
        changed = await state_set(services, telegram_id, "reference_search", data, state)
        await say(
            message,
            message_card(
                copy_text("review_catalogs._choice_reference_match.text_05"),
                copy_text("review_catalogs._choice_reference_match.text_06"),
            ),
            review_input_controls(changed, back=f"sw:refs:{data['request_id']}:0"),
        )
    elif value.get("create_new") and data["reference"]["kind"] in {"combat", "social"}:
        await start_new_technique(message, services, telegram_id, state)
    elif value.get("create_new") and data["reference"]["kind"] in {"item", "element", "stat"}:
        if data["reference"]["kind"] == "item":
            await start_new_item(message, services, telegram_id, state)
            return
        data.pop("equipment_metadata_step", None)
        data.pop("new_item_metadata", None)
        kind = data["reference"]["kind"]
        options = (
            ("talent", "skill", "chakra_control")
            if kind == "stat"
            else ("simple_chakra", "yin", "yang", "basic_element", "kekkei_genkai")
        )
        await choose_state(
            message,
            services,
            telegram_id,
            "reference_metadata",
            data,
            {
                "element": copy_text("review_catalogs._choice_reference_match.text_13"),
                "stat": copy_text("review_catalogs._choice_reference_match.text_14"),
            }[kind],
            [(DISPLAY[option], option) for option in options],
            state,
            title=copy_text("review_catalogs._choice_reference_match.text_15"),
        )
    else:
        await _preview_reference(message, services, telegram_id, state, value)


async def _choice_reference_metadata(message, services, telegram_id, state, value):
    """Advance from edited catalog metadata to the reference preview."""
    if state.payload["reference"]["kind"] == "item":
        # Forms opened before the full-card release must not confirm the old two-flag contract.
        await start_new_item(message, services, telegram_id, state)
        return
    if state.payload["reference"]["kind"] == "social":
        await start_new_technique(message, services, telegram_id, state)
        return
    await _preview_reference(message, services, telegram_id, state, {"create_new": True, "metadata": {"kind": value}})


async def _preview_reference(message, services, telegram_id, state, resolution):
    """Show the effect of resolving the selected reference or group."""
    data = deepcopy(state.payload)
    ref = data["reference"]
    paths = ref.get("paths", [ref["path"]])
    data["resolution"] = {key: value for key, value in resolution.items() if key != "name"}
    target = resolution.get("name", ref["reference"])
    if resolution.get("author_self"):
        target = data["snapshot"]["profile"]["name"] + copy_text("review_catalogs._preview_reference.text_01")
    elif resolution.get("author_unlinked"):
        target = copy_text("review_catalogs._preview_reference.text_02")
    text = (
        copy_text(
            "review_catalogs._preview_reference.text_03",
            value=catalog_label(ref),
            value_2=excerpt(ref["reference"]),
            value_3="Новая базовая запись" if resolution.get("create_new") else "Результат",
            value_4=excerpt(target),
            value_5=len(paths),
        )
        + reference_locations(paths, data["snapshot"])
        + copy_text("review_catalogs._preview_reference.text_04")
    )
    if ref["kind"] == "item" and resolution.get("create_new"):
        price = ref.get("metadata", {}).get("price_ryo")
        text += copy_text(
            "review_catalogs._preview_reference.text_05", value=price if price is not None else "не указана"
        )
        factor = resolution.get("metadata", {}).get("projectiles_per_unit")
        if factor is not None:
            text += copy_text("review_catalogs._preview_reference.text_06", factor=factor)
    await choose_state(
        message,
        services,
        telegram_id,
        "reference_confirm",
        data,
        text,
        [
            (copy_text("review_catalogs._preview_reference.text_07", value=len(paths)), {"confirm": True}),
            (copy_text("review_batches._confirmation.text_05"), {"back": True}),
        ],
        state,
        title=copy_text("review_catalogs._preview_reference.text_09"),
    )


async def _choice_reference_confirm(message, services, telegram_id, state, value):
    """Persist the confirmed reference choice at the current review version."""
    if value.get("back"):
        await reference_matches(message, services, telegram_id, state.payload, previous=state)
    elif value.get("confirm"):
        if state.payload["reference"]["kind"] in {"combat", "social"} and state.payload["resolution"].get("create_new"):
            await start_new_technique(message, services, telegram_id, state)
            return
        await confirm_reference(message, services, telegram_id, state, state.payload["resolution"])


async def _message_reference_search(message, services, telegram_id, state, text):
    """Search candidate records for the selected review reference."""
    await reference_matches(message, services, telegram_id, deepcopy(state.payload), text.strip(), state)


async def _message_reference_projectile_factor(message, services, telegram_id, state, text):
    """Preview a positive factor while preserving all already confirmed proposal facts."""
    try:
        value = Decimal(text.strip().replace(",", "."))
        if not value.is_finite() or value <= 0:
            raise InvalidOperation
    except InvalidOperation as exc:
        raise ApplicationValidationError(
            copy_text("review_catalogs._message_reference_projectile_factor.text_01")
        ) from exc
    # ItemTemplate stores Numeric(12, 3); preserve the exact confirmed measurement.
    if value >= Decimal("1000000000") or value != value.quantize(Decimal("0.001")):
        raise ApplicationValidationError(copy_text("review_catalogs._message_reference_projectile_factor.text_02"))
    ref = state.payload["reference"]
    resolution = deepcopy(ref.get("resolution") or {})
    if not projectile_factor_gap(ref) or resolution.get("create_new") is not True:
        raise ApplicationValidationError(copy_text("review_catalogs._choice_reference_match.text_01"))
    resolution["metadata"] = {**resolution.get("metadata", {}), "projectiles_per_unit": str(value)}
    await _preview_reference(message, services, telegram_id, state, resolution)
