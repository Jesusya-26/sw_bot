"""Read-only Telegram cards and bounded callback primitives."""

from collections.abc import Mapping

from aiogram.types import BufferedInputFile, InlineKeyboardButton, WebAppInfo

from sw_bot.interfaces.telegram.controls import send
from sw_bot.interfaces.telegram.dossier_pages import category_navigation, dossier_page
from sw_bot.interfaces.telegram.dossier_view import DOSSIER_CATEGORIES, render_dossier_category
from sw_bot.interfaces.telegram.presentation import (
    PROFILE_LABELS,
    REQUEST_TITLES,
    VALUE_LABELS,
    render_request,
)
from sw_bot.interfaces.telegram.style import card
from sw_bot.interfaces.telegram.text import in_workspace
from sw_bot.messages import text as copy_text
from sw_bot.modules.characters.presentation import presentation_for_current
from sw_bot.modules.dossiers.editing import LABELS as DOSSIER_LABELS

from .card_media import entity_card
from .form_common import describe_effects, describe_target_profile
from .queue_state import QUEUE_SORT_LABELS, queue_payload
from .registration_view import registration_description
from .review_changes import review_change_text, stored_section_changes
from .shinobipass_common import configured_app_url, dossier_appearance
from .village_views import show_village_card

LABELS = {
    **DOSSIER_LABELS,
    **PROFILE_LABELS,
    "budget_ryo": copy_text("navigation.text_01"),
    "awareness": copy_text("village_view.text_08"),
    "buildings": copy_text("navigation.text_03"),
    "mission_statistics": copy_text("style.text_25"),
    "budget_transactions": copy_text("navigation.text_05"),
    "balance_ryo": copy_text("navigation.text_06"),
}
DISPLAY = VALUE_LABELS

# Dossier screens depend on only these persisted sections.
DOSSIER_SECTION_SELECTION = {
    "overview": ("profile", "development"),
    "equipment": ("inventory", "wallet"),
    "combat": ("techniques",),
    "social": ("techniques",),
    "stats": ("stats",),
    "statistics": ("reputation", "statistics"),
    "features": ("features",),
}


async def named_profile(services, telegram_id, profile):
    """Resolve display names for the character's linked profile references."""
    result = dict(profile)
    for field in ("rank_id", "clan_id", "village_id"):
        if field in result:
            entry_id = result.pop(field)
            entry = (
                await services.catalogs.get_entry(
                    telegram_id=telegram_id, kind=field.removesuffix("_id"), entry_id=entry_id
                )
                if entry_id
                else None
            )
            result[field.removesuffix("_id")] = entry["name"] if entry else None
    return result


def describe(value, depth=0):
    """Format a value for a player-facing detail card."""
    if isinstance(value, dict):
        if "target_name" in value and "value" in value:
            return f"{value['target_name']}: {value['value']}/10"
        return "\n".join(
            f"{'  '*depth}{LABELS.get(key,key)}: {describe(item,depth+1)}"
            for key, item in value.items()
            if not key.endswith("_id") and key not in {"created_at", "updated_at", "storage_key"}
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


async def character_card(message, services, telegram_id, character_id, *, page=0, expected_attachment_id=None):
    """Open the character overview with the same portrait used by all dossier sections."""
    # Legacy photo buttons counted short caption pages, so resume at the full overview.
    if expected_attachment_id is not None:
        page = 0
    dossier = await services.character_queries.get_dossier(
        telegram_id=telegram_id, character_id=character_id, sections=DOSSIER_SECTION_SELECTION["overview"]
    )
    presenting = not in_workspace() and await presentation_for_current(services, telegram_id, character_id)
    sections = [(label, f"sw:sec:{character_id}:{section}") for section, label in DOSSIER_CATEGORIES.items()]
    appearance = await dossier_appearance(services, telegram_id, character_id)
    overview = render_dossier_category("overview", dossier.sections, appearance=appearance, presentation=presenting)
    rows = [sections[index : index + 2] for index in range(0, len(sections), 2)]
    rows += [
        [
            (copy_text("style.text_25"), "sw:missions:current:0"),
            (copy_text("application._route_callback.text_09"), f"sw:ledger:{character_id}:1"),
        ],
        [
            (copy_text("navigation.character_card.text_02"), f"sw:posts:{character_id}:1"),
            (copy_text("form_batch_changes._input.text_07"), f"sw:changes:{character_id}"),
        ],
    ]
    if dossier.status == "active":
        actor = await services.identity.get_actor(telegram_id=telegram_id)
        if actor.is_superadmin or dossier.village_id in actor.admin_village_ids:
            rows.append([(copy_text("changes.section.clan"), f"sw:chgedit:{character_id}:clan:overview")])
    rows.append(
        [
            (copy_text("navigation.character_card.text_05"), f"sw:files:c:{character_id}:all:0"),
            (copy_text("form_changes.handle_export_callback.text_01"), f"sw:export:{character_id}"),
        ]
    )
    current = await services.character_queries.get_current(telegram_id=telegram_id)
    if not in_workspace() and current is not None and current.character_id == character_id:
        rows.append([("Отключить спойлеры" if presenting else "Скрыть игровые данные", "sw:presentation")])
    rows.extend(category_navigation("overview", f"sw:sec:{character_id}"))
    rows.append([(copy_text("shinobipass.appearance"), f"sw:pass:appearance:{character_id}")])
    if not in_workspace():
        current = await services.character_queries.get_current(telegram_id=telegram_id)
        if current is not None and current.character_id == character_id:
            target = await services.conversations.get_character_draft(
                telegram_id=telegram_id, character_id=character_id, mode="target"
            )
            if target and target.payload.get("target_text"):
                rows.append([(copy_text("changes.target.resume"), f"sw:targetresume:{character_id}")])
    text, navigation = dossier_page(
        overview,
        context=copy_text("navigation.character_card.text_07"),
        page=page,
        callback=f"sw:sec:{character_id}:overview",
    )
    async with entity_card(
        services, telegram_id, "character", character_id, view_callback=f"sw:sec:{character_id}:overview:{page}"
    ):
        await send(message, text, navigation + rows)


async def character_menu(message, services, telegram_id, character_id, *, sections):
    """Show the requested set of dossier destinations after checking character access.

    The sections menu opens specific dossier categories. The secondary menu
    links to post history, attachments, export formats, and appearance settings.
    """
    dossier = await services.character_queries.get_dossier(
        telegram_id=telegram_id, character_id=character_id, sections=()
    )
    if sections:
        body = copy_text("navigation.character.sections_hint")
        rows = [[(label, f"sw:sec:{character_id}:{kind}")] for kind, label in DOSSIER_CATEGORIES.items()]
    else:
        body = copy_text("navigation.character.more_hint")
        rows = [
            [(copy_text("navigation.character_card.text_02"), f"sw:posts:{character_id}:1")],
            [(copy_text("navigation.character_card.text_05"), f"sw:files:c:{character_id}:all:0")],
            [(copy_text("navigation.character.pdf"), f"sw:export:{character_id}:pdf")],
            [(copy_text("form_changes.handle_export_callback.text_01"), f"sw:export:{character_id}")],
            [(copy_text("shinobipass.appearance"), f"sw:pass:appearance:{character_id}")],
        ]
    rows.append([(copy_text("application._route_callback.text_08"), f"sw:char:{character_id}")])
    await send(message, card(dossier.name, body), rows)


async def show_more(message, *, include_requests=False):
    """Open the secondary Telegram menu from the reply keyboard."""
    requests = [[(copy_text("presentation.main_keyboard.text_03"), "sw:requests:0")]] if include_requests else []
    body = (
        copy_text("navigation.main.more_requests_hint") if include_requests else copy_text("navigation.main.more_hint")
    )
    await send(
        message,
        card(copy_text("navigation.main.more"), body),
        [
            *requests,
            [(copy_text("presentation.main_keyboard.text_04"), "sw:help")],
            [(copy_text("shinobipass.menu"), "sw:pass")],
            [(copy_text("common.back"), "sw:home")],
        ],
    )


async def show_admin(message, services, telegram_id):
    """Present one entry for character browsing and a separate request queue."""
    actor = await services.identity.get_actor(telegram_id=telegram_id)
    workspace = _admin_workspace_row(message)
    if not (actor.is_superadmin or actor.admin_village_ids):
        if actor.is_questionnaire_reviewer:
            await send(
                message,
                card(copy_text("presentation.main_keyboard.text_05"), copy_text("questionnaire.reviewer_home")),
                [*workspace, [(copy_text("questionnaire.queue"), "sw:queue:0:auto:character_registration")]],
            )
            return
        await send(
            message,
            card(
                copy_text("presentation.main_keyboard.text_05"),
                copy_text("navigation.show_admin.text_02"),
                icon=copy_text("icons.locked"),
            ),
        )
        return
    state = await services.conversations.get(telegram_id=telegram_id)
    if state and state.step in {"character_browser", "character_search"}:
        await services.conversations.clear(telegram_id=telegram_id)
    rows = [
        *workspace,
        [(copy_text("navigation.show_admin.text_03"), "sw:queue:0:auto:all")],
        [
            (copy_text("navigation.show_admin.text_04"), "sw:chars:0:0"),
            (copy_text("navigation.show_admin.text_05"), "sw:villages"),
        ],
        [(copy_text("style.text_25"), "sw:missions:admin:0")],
    ]
    if actor.is_superadmin:
        rows.extend(
            [
                [(copy_text("review_checks._category.text_01"), "sw:catalog")],
                [(copy_text("navigation.show_admin.text_08"), "sw:users:0")],
                [(copy_text("shinobipass.content"), "sw:pass:content:0")],
            ]
        )
    await send(message, card(copy_text("presentation.main_keyboard.text_05"), copy_text("admin.home")), rows)


def _admin_workspace_row(message):
    """Link authorized private-chat menus to the configured administration page."""
    if in_workspace() or getattr(getattr(message, "chat", None), "type", None) != "private":
        return []
    target = configured_app_url("/app/admin")
    if target:
        return [[InlineKeyboardButton(text=copy_text("admin.open_workspace"), web_app=WebAppInfo(url=target))]]
    return []


async def character_list(message, services, telegram_id, cursor=0, archived=False, search=None):
    # Keep the navigation callback signature compatible with existing menu routes.
    # pylint: disable=too-many-arguments,too-many-positional-arguments
    """List the characters in the selected visibility and status scope."""
    state = await services.conversations.get(telegram_id=telegram_id)
    if search is None:
        search = (
            state.payload.get("search", "") if state and state.step in {"character_browser", "character_search"} else ""
        )
    search = search[:128]
    cards = await services.character_queries.list_visible(
        telegram_id=telegram_id, cursor=cursor, archived=archived, search=search
    )
    await services.conversations.set(
        telegram_id=telegram_id, step="character_browser", payload={"search": search, "archived": archived}
    )
    rows = []
    for item in cards:
        title = f"{item.name} · {item.rank_name}" if item.rank_name else item.name
        if item.can_open_dossier:
            rows.append([(title[:70], f"sw:char:{item.character_id}")])
        else:
            rows.append([InlineKeyboardButton(text=title[:70], url=item.profile_url)])
    if len(cards) == 10:
        rows.append(
            [(copy_text("dossier_pages.dossier_page.text_02"), f"sw:chars:{cards[-1].character_id}:{int(archived)}")]
        )
    rows.append(
        [
            (copy_text("navigation.character_list.text_02"), "sw:chars:0:0"),
            (copy_text("navigation.character_list.text_03"), "sw:chars:0:1"),
        ]
    )
    rows.append([(copy_text("navigation.character_list.text_04"), f"sw:searchchars:{int(archived)}")])
    if search:
        rows.append([(copy_text("navigation.character_list.text_05"), f"sw:chars:0:{int(archived)}:clear")])
    actor = await services.identity.get_actor(telegram_id=telegram_id)
    if actor.is_superadmin or actor.admin_village_ids:
        rows.append([(copy_text("village_view.village_buttons.text_06"), "sw:admin")])
    title = (
        copy_text("navigation.character_list.text_07") if archived else copy_text("navigation.character_list.text_08")
    )
    if cards:
        body = copy_text("navigation.character_list.text_09", value=len(cards))
    elif search:
        body = copy_text("navigation.character_list.text_10", search=search)
    else:
        body = (
            copy_text("navigation.character_list.text_11")
            if archived
            else copy_text("navigation.character_list.text_12")
        )
    if search:
        body = copy_text("navigation.character_list.text_13", search=search) + body
    if in_workspace():
        await send(
            message,
            card(title, body, icon=copy_text("icons.character")),
            rows,
            workspace_view={
                "kind": "characters",
                "search": search,
                "archived": archived,
                "entries": [
                    {"id": str(item.character_id), "name": item.name, "rank": item.rank_name, "status": item.status}
                    for item in cards
                ],
            },
        )
    else:
        await send(message, card(title, body, icon=copy_text("icons.character")), rows)


async def requests_list(message, services, telegram_id, offset=0, queue=False, status="auto", request_type=None):
    # Queue filters are optional callback inputs, retained for existing menu routes.
    # pylint: disable=too-many-arguments,too-many-positional-arguments
    """Display the player's requests or the review queue using the selected filters."""
    if queue:
        requests, has_next, queue_summary = await _review_queue_page(
            services, telegram_id, offset, status, request_type
        )
    else:
        requests = await services.requests.list_my_requests(telegram_id=telegram_id, offset=offset, limit=10)
        has_next = len(requests) == 10
        queue_summary = ""
    rows = [
        [
            (
                (
                    f"№{item.request_id} · {VALUE_LABELS.get(item.status, item.status)} · "
                    f"{item.description or REQUEST_TITLES.get(item.request_type, 'Игровая заявка')}"
                )[:80],
                f"sw:{'review' if queue else 'req'}:{item.request_id}",
            )
        ]
        for item in requests
    ]
    if has_next:
        rows.append(
            [
                (
                    copy_text("dossier_pages.dossier_page.text_02"),
                    f"sw:{'queue' if queue else 'requests'}:{offset+10}"
                    + (f":{status}:{request_type or 'all'}" if queue else ""),
                )
            ]
        )
    if queue:
        if offset:
            rows.append(
                [(copy_text("dossier_pages.dossier_page.text_01"), f"sw:queue:{max(0, offset - 10)}:{status}:all")]
            )
        rows.extend(
            [
                [("Автоматически", "sw:queue:0:auto:all")],
                [
                    (copy_text("queue.status.all"), "sw:queue:0:all:all"),
                    (copy_text("navigation.requests_list.text_03"), "sw:queue:0:pending:all"),
                ],
                [
                    (copy_text("navigation.requests_list.text_04"), "sw:queue:0:approved:all"),
                    (copy_text("navigation.requests_list.text_05"), "sw:queue:0:rejected:all"),
                    (copy_text("queue.status.cancelled"), "sw:queue:0:cancelled:all"),
                ],
                [
                    (copy_text("navigation.requests_list.text_06"), "sw:qfilters"),
                    (copy_text("queue.sort.title"), "sw:qsort"),
                ],
                [(copy_text("village_view.village_buttons.text_06"), "sw:admin")],
            ]
        )
    if requests:
        body = copy_text("navigation.requests_list.text_08", value=len(requests))
    elif queue:
        body = copy_text("navigation.requests_list.text_09")
    else:
        body = copy_text("navigation.requests_list.text_10")
    await send(
        message,
        card(
            copy_text("navigation.show_admin.text_03") if queue else copy_text("presentation.main_keyboard.text_03"),
            queue_summary + body,
            icon=copy_text("icons.card"),
        ),
        rows,
    )


async def _review_queue_page(services, telegram_id, offset, status, request_type):
    """Load one filtered review queue page and project its current filter summary."""
    payload = await queue_payload(services, telegram_id)
    filters = dict(payload["filters"])
    if request_type:
        filters["request_type"] = request_type
        payload["filter_labels"]["request_type"] = REQUEST_TITLES.get(request_type, request_type)
    payload.update(status=status, offset=offset, filters=filters)
    await services.conversations.set(telegram_id=telegram_id, step="review_queue", payload=payload)
    active_count = await services.moderation.count_review_queue(telegram_id=telegram_id)
    selected_status = None if status == "all" else status
    if status == "auto":
        pending = active_count
        if filters:
            pending = await services.moderation.count_review_queue(telegram_id=telegram_id, status="pending", **filters)
        selected_status = "pending" if pending else "approved"
    sort = payload["sort"]
    if sort == "auto":
        sort = {"pending": "priority", "approved": "decided"}.get(selected_status, "newest")
    filtered_count = await services.moderation.count_review_queue(
        telegram_id=telegram_id, status=selected_status, **filters
    )
    requests = await services.moderation.list_review_queue(
        telegram_id=telegram_id, offset=offset, status=selected_status, limit=10, sort=sort, **filters
    )
    has_next = offset + 10 < filtered_count
    status_label = {
        "all": copy_text("queue.status.all"),
        "pending": copy_text("navigation.requests_list.text_03"),
        "approved": copy_text("navigation.requests_list.text_04"),
        "rejected": copy_text("navigation.requests_list.text_05"),
        "cancelled": copy_text("queue.status.cancelled"),
    }.get(selected_status, copy_text("queue.status.all"))
    labels = payload.get("filter_labels", {})
    filter_lines = [
        f"{title}: {labels.get(key, REQUEST_TITLES.get(value, str(value)))}"
        for key, title in (
            ("request_type", copy_text("navigation.requests_list.text_14")),
            ("village_id", copy_text("dossier_view._overview.text_02")),
            ("submitter_user_id", copy_text("style.text_37")),
        )
        if (value := filters.get(key)) is not None
    ]
    description = "\n".join(filter_lines) or copy_text("navigation.requests_list.text_17")
    summary = copy_text(
        "navigation.requests_list.text_18",
        active_count=active_count,
        status_label=status_label,
        description=description,
        filtered_count=filtered_count,
        sort_label=QUEUE_SORT_LABELS[sort],
    )
    return requests, has_next, summary


async def request_card(message, services, telegram_id, request_id):
    """Show the submitted request and the actions permitted for this viewer."""
    request = await services.requests.get_request(telegram_id=telegram_id, request_id=request_id)
    rows = []
    text = render_request(request)
    if request.request_type == "character_registration":
        text += "\n\n" + await registration_description(services, telegram_id, request.payload)
        rows.extend(await _registration_request_actions(services, telegram_id, request, request_id))
    section_changes = stored_section_changes(request)
    if section_changes and (
        request.status != "approved" or tuple(request.payload.get("effects", ())) == request.effects
    ):
        text += "\n\n" + review_change_text(section_changes)
    elif request.payload.get("effects"):
        text += copy_text("form_review._review_content.text_08") + await describe_effects(
            services, telegram_id, request.payload["effects"]
        )
        if request.status == "approved":
            text += copy_text("navigation.request_card.text_04") + await describe_effects(
                services, telegram_id, request.effects
            )
    if request.payload.get("basis_url"):
        text += copy_text("navigation.request_card.text_05") + request.payload["basis_url"]
    if request.payload.get("target_profile") or request.payload.get("target_puppets"):
        text += "\n\n" + describe_target_profile(request.payload)
    if request.payload.get("schema_version") is not None and isinstance(request.payload.get("profile"), Mapping):
        rows.append([(copy_text("navigation.request_card.text_06"), f"sw:rsources:{request_id}")])
        rows.append([(copy_text("form_review._review_controls.text_04"), f"sw:dview:{request_id}")])
    rows.extend(await _request_status_actions(services, telegram_id, request, request_id))
    if request.result_character_id:
        rows.append([(copy_text("form_common.text_17"), f"sw:char:{request.result_character_id}")])
    if request.registration_request_id is not None:
        rows.append([(copy_text("form_review._review_controls.text_03"), f"sw:req:{request.registration_request_id}")])
    if request.request_type == "mission" and request.payload.get("mission_id"):
        rows.append([(copy_text("attachments._back.text_02"), f"sw:mission:{request.payload['mission_id']}")])
    rows.append([(copy_text("navigation.request_card.text_13"), "sw:requests:0")])
    await send(message, text, rows)


async def _registration_request_actions(services, telegram_id, request, request_id):
    """Offer registration continuation only to the owner of the approved request."""
    rows = []
    if request.status == "approved":
        actor = await services.identity.get_actor(telegram_id=telegram_id)
        if actor.user_id == request.submitter_user_id:
            registration = await services.registration.get_state(telegram_id=telegram_id)
            if registration.state == "approved" and registration.request_id == request_id:
                rows.append([(copy_text("application.show_start.text_17"), "sw:istart")])
    elif request.status in {"rejected", "cancelled"}:
        rows.append([(copy_text("navigation.request_card.text_02"), "sw:register")])
    return rows


async def _request_status_actions(services, telegram_id, request, request_id):
    """Provide review, cancellation and retry controls for the viewer's current role."""
    rows = []
    if request.status == "pending":
        actor = await services.identity.get_actor(telegram_id=telegram_id)
        questionnaire = request.request_type == "character_registration"
        can_review = (
            actor.is_questionnaire_reviewer and actor.user_id != request.submitter_user_id
            if questionnaire
            else request.village_id in actor.admin_village_ids
        )
        if actor.is_superadmin or can_review:
            rows.append([(copy_text("navigation.request_card.text_08"), f"sw:review:{request_id}")])
        if not questionnaire or actor.is_superadmin or actor.user_id == request.submitter_user_id:
            rows.append([(copy_text("navigation.request_card.text_09"), f"sw:cancelask:{request_id}")])
    elif request.status == "rejected" and request.payload.get("proposal_kind") == "dossier_change":
        actor = await services.identity.get_actor(telegram_id=telegram_id)
        if request.submitter_user_id == actor.user_id:
            if request.payload.get("target_dossier") and request.subject_character_id:
                rows.append([(copy_text("changes.target.replace"), f"sw:targetresume:{request.subject_character_id}")])
            elif request.payload.get("effects"):
                rows.append([(copy_text("changes.summary.retry"), f"sw:retrychange:{request_id}")])
    return rows


async def show_sources(message, services, telegram_id, target_id, request=False):
    """Send or list source documents the current actor is allowed to view."""
    sources = await (
        services.workflow.list_sources(telegram_id=telegram_id, request_id=target_id)
        if request
        else services.character_queries.get_source(telegram_id=telegram_id, character_id=target_id)
    )
    if not sources:
        await send(
            message,
            card(
                copy_text("navigation.request_card.text_06"),
                copy_text("navigation.show_sources.text_02"),
                icon=copy_text("icons.folder"),
            ),
            [
                [
                    (
                        (
                            copy_text("application._route_callback.text_04")
                            if request
                            else copy_text("application._route_callback.text_08")
                        ),
                        f"sw:{'req' if request else 'char'}:{target_id}",
                    )
                ]
            ],
        )
    for source in sources:
        data = await services.documents.read(source["storage_key"], expected_sha256=source["sha256"])
        await message.answer_document(
            BufferedInputFile(data, filename=source["file_name"]),
            caption=copy_text("navigation.show_sources.text_05"),
            parse_mode=None,
        )


async def show_village(message, services, telegram_id, village_id=None, private=False):
    """Open the village card in its public or administrative view."""
    await show_village_card(message, services, telegram_id, village_id, private)
