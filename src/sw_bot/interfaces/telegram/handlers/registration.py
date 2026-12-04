"""Collect registration evidence before enabling the existing dossier-upload flow."""

from copy import deepcopy

from sw_bot.application.errors import ConflictError
from sw_bot.interfaces.telegram.controls import send
from sw_bot.interfaces.telegram.style import card
from sw_bot.messages import text as copy_text
from sw_bot.modules.characters.profile_links import (
    normalize_origin_post_urls,
    normalize_questionnaire_url,
)

from .form_common import choose_state
from .navigation import character_list
from .registration_view import BONUS_TITLES, registration_description

PAGE_SIZE = 8


async def open_registration(message, services, telegram_id):
    """Resume an owned form or show the current evidence-review result."""
    registration = await services.registration.get_state(telegram_id=telegram_id)
    if registration.state in {"pending", "approved"}:
        approved = registration.state == "approved"
        text = (
            copy_text("registration.open_registration.text_01")
            if approved
            else copy_text("registration.open_registration.text_02")
        )
        rows = [[(copy_text("notifications.make_sender.sender.text_02"), f"sw:req:{registration.request_id}")]]
        if approved:
            rows.insert(0, [(copy_text("application.show_start.text_17"), "sw:istart")])
        else:
            rows.append([(copy_text("navigation.request_card.text_09"), f"sw:cancelask:{registration.request_id}")])
        rows.append([(copy_text("application._cancel_input.text_05"), "sw:chars:0:1")])
        await send(
            message,
            card(
                (
                    copy_text("registration.open_registration.text_07")
                    if approved
                    else copy_text("application.show_start.text_08")
                ),
                text,
            ),
            rows,
        )
        return
    current = await services.conversations.get(telegram_id=telegram_id)
    data = (
        deepcopy(current.payload)
        if current and current.payload.get("mode") == "registration"
        else {"mode": "registration"}
    )
    text = copy_text("registration.intro")
    if registration.decision_comment:
        text += copy_text("registration.open_registration.text_10") + registration.decision_comment
    values = [(copy_text("registration.open_registration.text_11"), "questionnaire")]
    if data.get("questionnaire_url"):
        values.insert(
            0, (copy_text("registration.open_registration.text_12"), data.get("registration_step", "questionnaire"))
        )
    values.append((copy_text("application._cancel_input.text_05"), "archive"))
    await choose_state(
        message,
        services,
        telegram_id,
        "registration_choice",
        data,
        text,
        values,
        current,
        title=copy_text("registration.open_registration.text_14"),
    )


# The message, actor and revision are shared across the three registration inputs.
# pylint: disable-next=too-many-arguments,too-many-positional-arguments
async def _input(message, services, telegram_id, data, previous, field):
    """Retain a revision-bound back button while collecting one field as text."""
    if field == "questionnaire":
        text = copy_text("registration._input.text_01")
        values = [(copy_text("registration._input.text_02"), "village")] if data.get("questionnaire_url") else []
        back = "begin"
    elif field == "posts":
        text = copy_text("registration._input.text_03")
        values = (
            [(copy_text("registration._input.text_04"), "confirm")]
            if len(data.get("origin_post_urls", ())) == 1
            else []
        )
        back = (
            "clan" if data.get("origin_mode") == "clan" else "bonus" if data.get("origin_mode") == "bonus" else "origin"
        )
    else:
        text, values, back = copy_text("registration._input.text_06"), [], "clan"
    values.append((copy_text("dossier_pages.dossier_page.text_01"), back))
    await choose_state(
        message,
        services,
        telegram_id,
        "registration_input",
        {**data, "registration_step": field},
        text,
        values,
        previous,
        title={
            "questionnaire": copy_text("dossier_view._overview.text_08"),
            "posts": copy_text("presentation.text_86"),
            "clan_search": copy_text("registration._input.text_10"),
        }[field],
    )


# pylint: disable-next=too-many-arguments,too-many-positional-arguments
async def _catalog(message, services, telegram_id, data, previous, kind, *, offset=0, query=""):
    """Page a small public catalog and preserve the intended registration village."""
    rows = await services.catalogs.search_entries(telegram_id=telegram_id, kind=kind, query=query, limit=100)
    rows = (
        [row for row in rows if row.get("status", "active") == "active"]
        if kind == "village"
        else [
            row
            for row in rows
            if row.get("affiliation_kind") != "none" and row.get("village_id") in (None, data["village_id"])
        ]
    )
    if offset < 0 or offset and offset >= len(rows):
        raise ConflictError(copy_text("registration._catalog.text_01"))
    values = [(row["name"], {"select": row[f"{kind}_id"], "kind": kind}) for row in rows[offset : offset + PAGE_SIZE]]
    if offset:
        values.append(
            (copy_text("registration._catalog.text_02"), {"page": offset - PAGE_SIZE, "kind": kind, "query": query})
        )
    if offset + PAGE_SIZE < len(rows):
        values.append(
            (copy_text("registration._catalog.text_03"), {"page": offset + PAGE_SIZE, "kind": kind, "query": query})
        )
    if kind == "clan":
        values.append((copy_text("form_catalog_admin.show_entries.text_03"), "clan_search"))
    values.append((copy_text("dossier_pages.dossier_page.text_01"), "questionnaire" if kind == "village" else "origin"))
    if kind == "village":
        prompt = copy_text("registration._catalog.text_06") if rows else copy_text("registration.catalog.no_villages")
    else:
        prompt = copy_text("registration._catalog.text_07") if rows else copy_text("registration.catalog.no_clans")
    await choose_state(
        message,
        services,
        telegram_id,
        "registration_choice",
        {**data, "registration_step": kind},
        prompt,
        values,
        previous,
        title=copy_text("dossier_view._overview.text_02") if kind == "village" else copy_text("display_values.text_38"),
    )


async def _origin(message, services, telegram_id, data, previous):
    """Present the available character origins in the registration form."""
    await choose_state(
        message,
        services,
        telegram_id,
        "registration_choice",
        {**data, "registration_step": "origin"},
        copy_text("registration._origin.text_01"),
        [
            (copy_text("registration._origin.text_02"), {"origin": "clan"}),
            (copy_text("registration._origin.text_03"), {"origin": "bonus"}),
            (copy_text("registration._origin.text_04"), {"origin": "none"}),
            (copy_text("dossier_pages.dossier_page.text_01"), "village"),
        ],
        previous,
        title=copy_text("registration._origin.text_06"),
    )


async def _bonus(message, services, telegram_id, data, previous):
    """Ask the player to select the bonus associated with their chosen origin."""
    await choose_state(
        message,
        services,
        telegram_id,
        "registration_choice",
        {**data, "registration_step": "bonus"},
        copy_text("registration._bonus.text_01"),
        [(label, {"bonus": key}) for key, label in BONUS_TITLES.items()]
        + [(copy_text("dossier_pages.dossier_page.text_01"), "origin")],
        previous,
        title=copy_text("registration._bonus.text_03"),
    )


async def _confirm(message, services, telegram_id, data, previous):
    """Show the registration summary before submitting the request."""
    data = {**data, "registration_step": "confirm"}
    data["questionnaire_url"] = normalize_questionnaire_url(data.get("questionnaire_url"), required=True)
    data["origin_post_urls"] = normalize_origin_post_urls(data.get("origin_post_urls", []), required=True, single=True)
    text = await registration_description(services, telegram_id, data)
    await choose_state(
        message,
        services,
        telegram_id,
        "registration_confirm",
        data,
        text + copy_text("registration._confirm.text_01") + copy_text("questionnaire.routing"),
        [
            (copy_text("imports.show_import.text_06"), "submit"),
            (copy_text("registration._confirm.text_03"), "questionnaire"),
            (copy_text("registration._confirm.text_04"), "origin"),
            (copy_text("registration._confirm.text_05"), "posts"),
        ],
        previous,
        title=copy_text("presentation.text_74"),
    )


# Keep each persisted registration choice visible in its dispatcher.
# pylint: disable-next=too-many-branches
async def choose_registration(message, services, telegram_id, state, value):
    """Advance only choices issued by the current persistent form revision."""
    data = deepcopy(state.payload)
    if value == "submit":
        request = await services.registration.submit(
            telegram_id=telegram_id,
            village_id=data["village_id"],
            questionnaire_url=data["questionnaire_url"],
            origin_post_urls=data.get("origin_post_urls", []),
            clan_id=data.get("clan_id"),
            clanless_bonus_kind=data.get("clanless_bonus_kind"),
            submission_key=f"registration:{state.draft_id}",
        )
        await services.conversations.clear(telegram_id=telegram_id)
        await send(
            message,
            card(
                copy_text("registration.choose_registration.text_01"),
                copy_text("registration.choose_registration.text_02", request_id=request.request_id),
            ),
            [[(copy_text("notifications.make_sender.sender.text_02"), f"sw:req:{request.request_id}")]],
        )
    elif value == "begin":
        await open_registration(message, services, telegram_id)
    elif value == "archive":
        await character_list(message, services, telegram_id, archived=True)
    elif isinstance(value, str) and value in {"questionnaire", "posts", "clan_search"}:
        await _input(message, services, telegram_id, data, state, value)
    elif isinstance(value, str) and value in {"village", "clan"}:
        await _catalog(message, services, telegram_id, data, state, value)
    elif value == "origin":
        await _origin(message, services, telegram_id, data, state)
    elif value == "bonus":
        await _bonus(message, services, telegram_id, data, state)
    elif value == "confirm":
        await _confirm(message, services, telegram_id, data, state)
    elif isinstance(value, dict) and "page" in value:
        await _catalog(
            message,
            services,
            telegram_id,
            data,
            state,
            value["kind"],
            offset=value["page"],
            query=value.get("query", ""),
        )
    elif isinstance(value, dict) and "select" in value:
        entry = await services.catalogs.get_entry(telegram_id=telegram_id, kind=value["kind"], entry_id=value["select"])
        data[f"{value['kind']}_id"] = entry[f"{value['kind']}_id"]
        if value["kind"] == "village":
            data.update(clan_id=None, clanless_bonus_kind=None, origin_post_urls=[])
            await _origin(message, services, telegram_id, data, state)
        else:
            data["clanless_bonus_kind"] = None
            await _input(message, services, telegram_id, data, state, "posts")
    elif isinstance(value, dict) and "origin" in value:
        data.update(origin_mode=value["origin"], clan_id=None, clanless_bonus_kind=None, origin_post_urls=[])
        if value["origin"] == "clan":
            await _catalog(message, services, telegram_id, data, state, "clan")
        elif value["origin"] == "bonus":
            await _bonus(message, services, telegram_id, data, state)
        else:
            await _input(message, services, telegram_id, data, state, "posts")
    elif isinstance(value, dict) and "bonus" in value:
        if value["bonus"] not in BONUS_TITLES:
            raise ConflictError(copy_text("registration.choose_registration.text_04"))
        data.update(clan_id=None, clanless_bonus_kind=value["bonus"])
        await _input(message, services, telegram_id, data, state, "posts")
    else:
        raise ConflictError(copy_text("registration.choose_registration.text_05"))


async def message_registration(message, services, telegram_id, state, text):
    """Normalize public links before retaining them in a restart-safe form draft."""
    data = deepcopy(state.payload)
    step = data["registration_step"]
    if step == "questionnaire":
        data["questionnaire_url"] = normalize_questionnaire_url(text.strip(), required=True)
        await _catalog(message, services, telegram_id, data, state, "village")
    elif step == "posts":
        data["origin_post_urls"] = normalize_origin_post_urls(
            [line.strip() for line in text.splitlines() if line.strip()], required=True, single=True
        )
        await _confirm(message, services, telegram_id, data, state)
    elif step == "clan_search":
        await _catalog(message, services, telegram_id, data, state, "clan", query=text.strip())
    else:
        raise ConflictError(copy_text("registration.message_registration.text_01"))


async def handle_registration_callback(message, services, telegram_id, action, parts):
    """Route character registration callbacks through the current form state."""
    if action != "register" or parts:
        return False
    await open_registration(message, services, telegram_id)
    return True
