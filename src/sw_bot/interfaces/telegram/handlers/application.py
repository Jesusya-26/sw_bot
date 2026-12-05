"""Private Telegram routing; authority and writes live in application services."""

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import InaccessibleMessage, InlineKeyboardButton, WebAppInfo

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.interfaces.telegram.controls import number, send, version_number
from sw_bot.interfaces.telegram.presentation import main_keyboard
from sw_bot.interfaces.telegram.style import card
from sw_bot.interfaces.telegram.text import editing_message, in_workspace, send_text
from sw_bot.messages import text as copy_text
from sw_bot.modules.conversations.service import character_form_kind
from sw_bot.shared.errors.common import AccessDeniedError, EntityNotFoundById

from .attachments import ATTACHMENT_ACTIONS, show_gallery
from .form_catalog_batches import handle_catalog_admin_upload
from .form_common import finish_review_input, review_input_controls
from .form_missions import MISSION_ACTIONS, mission_card, show_missions
from .form_posts import show_posts
from .forms import handle_form_callback, handle_form_message
from .imports import handle_import_callback, handle_import_message
from .input_navigation import accepts_input, describe_input, resume_input
from .navigation import (
    character_card,
    character_list,
    character_menu,
    request_card,
    requests_list,
    show_admin,
    show_more,
    show_sources,
    show_village,
)
from .registration import open_registration
from .request_dossier import handle_character_dossier_callback, handle_request_dossier_callback
from .request_recipients import choose_recipients
from .shinobipass import handle_callback as handle_pass_callback
from .shinobipass import handle_message as handle_pass_message
from .shinobipass import show_home as show_pass
from .shinobipass_common import configured_app_url
from .village_management import MANAGEMENT_ACTIONS
from .village_views import VILLAGE_ACTIONS, show_village_card
from .world_map import show_world_map

_REVIEW_EXIT_ACTIONS = {
    "home",
    "admin",
    "review",
    "rchecks",
    "rfix",
    "redit",
    "refs",
    "rext",
    "rlist",
    "reffects",
    "rbgroup",
    "rbstart",
    "rstatcode",
    "req",
    "queue",
    "requests",
    "rvview",
    "rvsec",
    "dview",
    "dsec",
    "rsources",
    "char",
    "charsections",
    "charmore",
    "chars",
    "sec",
    "cphoto",
    "sources",
    "village",
    "villages",
    "users",
    "user",
    "catalog",
    "ledger",
    "posts",
    "post",
    "changes",
    "chgedit",
    "profile",
    "status",
    "adjust",
    "postnew",
    "postchange",
    "retrychange",
    "targetresume",
    "export",
    "presentation",
    "register",
    "pass",
}
_REVIEW_EXIT_ACTIONS.update(MISSION_ACTIONS)
_REVIEW_EXIT_ACTIONS.update(ATTACHMENT_ACTIONS)
_REVIEW_EXIT_ACTIONS.update(VILLAGE_ACTIONS | MANAGEMENT_ACTIONS)


# pylint: disable-next=too-many-branches
async def _cancel_input(message, services, telegram_id, parts):
    """Discard only the current input, then reload its surrounding authorized screen."""
    if len(parts) not in (0, 2):
        raise ValueError("invalid cancellation")
    state = await services.conversations.get(telegram_id=telegram_id)
    if parts and (state is None or state.draft_id != number(parts[0]) or state.revision != number(parts[1])):
        raise ConflictError(copy_text("application._cancel_input.text_01"))
    if state and state.step in {"notification_recipients", "notification_recipient_input"}:
        await choose_recipients(message, services, telegram_id, state, "back")
        return
    payload = state.payload if state else {}
    if state and character_form_kind(state.step, payload):
        await services.conversations.clear(telegram_id=telegram_id, previous=state)
        if payload.get("_review_queue"):
            await services.conversations.set(
                telegram_id=telegram_id, step="review_queue", payload=payload["_review_queue"]
            )
        if payload.get("_return_to", "").startswith("sw:sec:"):
            await handle_character_dossier_callback(
                message, services, telegram_id, "sec", payload["_return_to"].split(":")[2:]
            )
            return
    else:
        await finish_review_input(services, telegram_id)
    if state and state.step.startswith("attachment_"):
        await show_gallery(
            message,
            services,
            telegram_id,
            payload["target_kind"],
            payload["target_id"],
            return_to=payload.get("return_to"),
        )
    elif payload.get("catalog_admin"):
        await handle_form_callback(
            message, services, telegram_id, "catalog", [payload["kind"]] if payload.get("kind") else []
        )
    elif payload.get("request_id") is not None:
        await handle_form_callback(message, services, telegram_id, "review", [str(payload["request_id"])])
    elif payload.get("mission_id") is not None:
        await mission_card(message, services, telegram_id, number(str(payload["mission_id"])))
    elif payload.get("character_id") is not None:
        await character_card(message, services, telegram_id, number(str(payload["character_id"])))
    elif payload.get("mode") == "registration":
        await open_registration(message, services, telegram_id)
    elif payload.get("user_id") is not None:
        await handle_form_callback(message, services, telegram_id, "user", [str(payload["user_id"])])
    elif payload.get("village_id") is not None:
        await show_village_card(message, services, telegram_id, payload["village_id"], private=True)
    elif state and state.step.startswith("import_") and payload.get("draft_id") is not None:
        await handle_import_callback(message, services, telegram_id, "iview", [str(payload["draft_id"])])
    else:
        actor = await services.identity.get_actor(telegram_id=telegram_id)
        await send_text(
            message,
            card(
                copy_text("application._cancel_input.text_02"),
                copy_text("application._cancel_input.text_03"),
                icon=copy_text("icons.success"),
            ),
            await _game_keyboard(services, actor, telegram_id),
        )


async def _leave_review_input(services, telegram_id, action):
    """Prevent later free text from changing an input after direct navigation leaves it."""
    if action not in _REVIEW_EXIT_ACTIONS:
        return
    state = await services.conversations.get(telegram_id=telegram_id)
    if state and state.step.startswith("pass_") and action != "pass":
        await services.conversations.clear(telegram_id=telegram_id)
        return
    if state and character_form_kind(state.step, state.payload):
        if state.payload.get("_review_queue"):
            await finish_review_input(services, telegram_id)
        else:
            await services.conversations.pause(telegram_id=telegram_id, previous=state)
        return
    if state and (
        state.payload.get("request_id") is not None
        or state.payload.get("catalog_admin")
        or state.step in {"notification_recipients", "notification_recipient_input"}
        or state.step.startswith("mission_")
        or state.step.startswith("attachment_")
        or state.step.startswith("village_manage")
    ):
        await finish_review_input(services, telegram_id)


async def _game_keyboard(services, actor, telegram_id):
    """Offer the cabinet shortcut whenever the current chat menu is rebuilt."""
    available = bool(configured_app_url("/app/player")) and not in_workspace()
    subscribed = available and (await services.shinobipass.status(telegram_id=telegram_id)).active
    return main_keyboard(actor, player_cabinet=subscribed)


async def _open_player_cabinet(message, services, telegram_id):
    """An inline Web App button supplies the signed identity required by the cabinet."""
    status = await services.shinobipass.status(telegram_id=telegram_id)
    target = configured_app_url("/app/player")
    rows = []
    if not status.active:
        body = copy_text("shinobipass.required")
        rows.append([(copy_text("shinobipass.menu"), "sw:pass")])
    elif not target:
        body = copy_text("shinobipass.player.unavailable")
    else:
        body = copy_text("shinobipass.player.prompt")
        rows.append([InlineKeyboardButton(text=copy_text("shinobipass.player.open"), web_app=WebAppInfo(url=target))])
    await send(message, card(copy_text("shinobipass.player.menu"), body), rows)


async def show_start(message, services):
    """Route the user to registration, onboarding or their active character menu."""
    if message.chat.type != "private" or message.from_user is None:
        await send(
            message,
            card(
                copy_text("application.show_start.text_01"),
                copy_text("application.show_start.text_02"),
                icon=copy_text("icons.locked"),
            ),
        )
        return
    user = message.from_user
    actor = await services.identity.ensure_user(
        telegram_id=user.id,
        username=user.username,
        first_name=user.first_name,
        last_name=user.last_name,
    )
    state = await services.identity.get_onboarding_state(telegram_id=user.id)
    if state.state == "blocked":
        await send(
            message,
            card(
                copy_text("application.show_start.text_03"),
                copy_text("application.show_start.text_04"),
                icon=copy_text("icons.locked"),
            ),
        )
        return
    conversation = await services.conversations.get(telegram_id=user.id)
    has_input = accepts_input(conversation)
    text = card(copy_text("common.brand"), copy_text("start.returning"))
    if state.state == "pending":
        text = card(
            copy_text("application.show_start.text_06"),
            copy_text("start.import_pending", pending_request_id=state.pending_request_id),
            icon=copy_text("icons.pending"),
        )
    elif state.state == "registration_pending":
        text = card(
            copy_text("application.show_start.text_08"),
            copy_text("start.registration_pending"),
            icon=copy_text("icons.pending"),
        )
    elif state.state == "needs_registration":
        text = card(copy_text("common.brand"), copy_text("start.welcome"))
    elif state.state == "needs_dossier":
        text = card(copy_text("common.brand"), copy_text("application.show_start.text_11"))
    await send_text(message, text, await _game_keyboard(services, actor, user.id))
    if state.state in {"needs_registration", "registration_pending"} and not has_input:
        await open_registration(message, services, user.id)
    if state.state == "needs_dossier" and not has_input:
        draft = await services.dossiers.get_draft(telegram_id=user.id)
        await send(
            message,
            card(
                copy_text("application.show_start.text_12") if draft else copy_text("application.show_start.text_13"),
                (copy_text("start.resume_import") if draft else copy_text("start.upload_hint")),
                icon=copy_text("icons.registration"),
            ),
            [
                [
                    (
                        (
                            copy_text("application.show_start.text_12")
                            if draft
                            else copy_text("application.show_start.text_17")
                        ),
                        f"sw:iview:{draft.draft_id}" if draft else "sw:istart",
                    )
                ]
            ],
        )
    if has_input:
        try:
            context = await describe_input(services, user.id, conversation)
        except (AccessDeniedError, EntityNotFoundById, ApplicationValidationError):
            return
        await send(
            message,
            card(
                copy_text("input.saved_title"),
                copy_text("input.saved_body", context=context),
                icon=copy_text("icons.registration"),
            ),
            [
                [(copy_text("input.continue"), f"sw:resume:{conversation.draft_id}:{conversation.revision}")],
                *review_input_controls(conversation),
            ],
        )


async def on_message(message, services):
    # Menu dispatch exits after each handled route; forms own their individual flows.
    # pylint: disable=too-many-return-statements,too-many-branches
    """Dispatch private messages to the current input flow or the main bot navigation."""
    if message.chat.type != "private" or message.from_user is None:
        return
    telegram_id = message.from_user.id
    actor = await services.identity.get_actor(telegram_id=telegram_id)
    text = message.text or ""
    if text in {copy_text("shinobipass.player.menu"), copy_text("shinobipass.player.previous_menu")}:
        await _open_player_cabinet(message, services, telegram_id)
        return
    if text == copy_text("shinobipass.menu") or text.split(maxsplit=1)[0:1] == ["/shinobipass"]:
        await _leave_review_input(services, telegram_id, "requests")
        await show_pass(message, services, telegram_id)
        return
    if text in {
        copy_text("presentation.main_keyboard.text_01"),
        copy_text("presentation.main_keyboard.text_02"),
        copy_text("presentation.main_keyboard.text_03"),
        copy_text("style.text_25"),
        copy_text("presentation.main_keyboard.text_05"),
        copy_text("presentation.main_keyboard.text_04"),
        copy_text("navigation.main.more"),
    }:
        await _leave_review_input(services, telegram_id, "requests")
    if text == copy_text("presentation.main_keyboard.text_01"):
        await _show_my_character(message, services, telegram_id)
        return
    if text == copy_text("presentation.main_keyboard.text_02"):
        await show_village(message, services, telegram_id)
        return
    if text == copy_text("presentation.main_keyboard.text_03"):
        await requests_list(message, services, telegram_id)
        return
    if text == copy_text("style.text_25"):
        await show_missions(message, services, telegram_id)
        return
    if text == copy_text("presentation.main_keyboard.text_05"):
        await show_admin(message, services, telegram_id)
        return
    if text == copy_text("navigation.main.more"):
        await show_more(
            message,
            include_requests=bool(actor.is_superadmin or actor.admin_village_ids or actor.is_questionnaire_reviewer),
        )
        return
    if text == copy_text("presentation.main_keyboard.text_04"):
        await send(
            message,
            card(
                copy_text("presentation.main_keyboard.text_04"),
                copy_text("help.main"),
                icon=copy_text("icons.help"),
            ),
            [[(copy_text("common.back"), "sw:home")]],
        )
        return
    conversation = await services.conversations.get(telegram_id=telegram_id)
    if conversation and await handle_pass_message(message, services, telegram_id, conversation):
        return
    if conversation and await handle_catalog_admin_upload(message, services, telegram_id, conversation):
        return
    if conversation and await handle_import_message(message, services, telegram_id, conversation):
        return
    if conversation and await handle_form_message(message, services, telegram_id, conversation):
        return
    await send(
        message,
        card(copy_text("application.on_message.text_21"), copy_text("common.navigation_hint")),
    )


async def _show_my_character(message, services, telegram_id):
    """Open the active dossier or show the player's next onboarding action.

    Pending imports link to their existing request. The upload action is offered
    once the questionnaire and origin evidence have been approved.
    """
    current = await services.character_queries.get_current(telegram_id=telegram_id)
    if current:
        await character_card(message, services, telegram_id, current.character_id)
        return
    onboarding = await services.identity.get_onboarding_state(telegram_id=telegram_id)
    if onboarding.state in {"needs_registration", "registration_pending"}:
        await open_registration(message, services, telegram_id)
        return
    title = copy_text("presentation.main_keyboard.text_01")
    body = copy_text("application.on_message.text_09")
    icon = copy_text("icons.character")
    rows = []
    if onboarding.state == "pending":
        title = copy_text("application.show_start.text_06")
        body = copy_text("start.import_pending", pending_request_id=onboarding.pending_request_id)
        icon = copy_text("icons.pending")
        rows.append(
            [(copy_text("notifications.make_sender.sender.text_02"), f"sw:req:{onboarding.pending_request_id}")]
        )
    elif onboarding.state == "needs_dossier":
        body = copy_text("application.on_message.dossier_ready")
        rows.append([(copy_text("application.show_start.text_17"), "sw:istart")])
    rows.append([(copy_text("application.on_message.text_11"), "sw:chars:0:1")])
    await send(message, card(title, body, icon=icon), rows)


async def on_callback(query, services):
    """Validate and acknowledge a Telegram callback before routing the action."""
    message = query.message
    if isinstance(message, InaccessibleMessage):
        await query.answer(copy_text("application.on_callback.text_01"), show_alert=True)
        return
    if message is None or message.chat.type != "private" or message.chat.id != query.from_user.id:
        await query.answer(copy_text("application.on_callback.text_02"), show_alert=True)
        return
    telegram_id = query.from_user.id
    await services.identity.get_actor(telegram_id=telegram_id)
    with editing_message(message):
        await _route_callback(query, services, message, telegram_id)


async def _route_callback(query, services, message, telegram_id):
    """Keep callback shape checks beside the corresponding authorized service call."""
    # pylint: disable=too-many-branches,too-many-statements
    try:
        prefix, action, *parts = (query.data or "").split(":")
        if prefix != "sw":
            raise ValueError("unknown callback")
        if action == "home" and not parts:
            await _leave_review_input(services, telegram_id, "home")
            actor = await services.identity.get_actor(telegram_id=telegram_id)
            await send_text(
                message,
                card(copy_text("common.main_menu"), copy_text("common.main_menu_hint")),
                await _game_keyboard(services, actor, telegram_id),
            )
            await query.answer()
            return
        if action == "presentation" and not parts:
            current = await services.character_queries.get_current(telegram_id=telegram_id)
            if current is None:
                raise ValueError("no current character")
            enabled = not await services.identity.get_presentation_mode(telegram_id=telegram_id)
            await services.identity.set_presentation_mode(telegram_id=telegram_id, enabled=enabled)
            await character_card(message, services, telegram_id, current.character_id)
            await query.answer()
            return
        # Validate numeric identifiers before delegating, including malformed legacy buttons.
        if action in {"approve", "isubmit"}:
            if len(parts) != 2:
                raise ValueError("invalid confirmation")
            number(parts[0])
            (version_number if action == "approve" else number)(parts[1])
        if action == "reset":
            await _cancel_input(message, services, telegram_id, parts)
            await query.answer()
            return
        if action == "resume":
            current = await services.conversations.get(telegram_id=telegram_id)
            if (
                len(parts) != 2
                or not accepts_input(current)
                or current.draft_id != number(parts[0])
                or current.revision != version_number(parts[1])
            ):
                raise ConflictError(copy_text("application._cancel_input.text_01"))
            await resume_input(message, services, telegram_id, current)
            await query.answer()
            return
        await _leave_review_input(services, telegram_id, action)
        if action == "pass":
            await handle_pass_callback(message, services, telegram_id, parts)
            await query.answer()
            return
        if await handle_import_callback(message, services, telegram_id, action, parts):
            await query.answer()
            return
        if await handle_request_dossier_callback(message, services, telegram_id, action, parts):
            await query.answer()
            return
        if await handle_character_dossier_callback(message, services, telegram_id, action, parts):
            await query.answer()
            return
        if await handle_form_callback(message, services, telegram_id, action, parts):
            await query.answer()
            return
        if action == "admin" and not parts:
            await show_admin(message, services, telegram_id)
        elif action == "help" and not parts:
            await send(
                message,
                card(copy_text("presentation.main_keyboard.text_04"), copy_text("help.main")),
                [[(copy_text("common.back"), "sw:home")]],
            )
        elif action in {"charsections", "charmore"} and len(parts) == 1:
            await character_menu(message, services, telegram_id, number(parts[0]), sections=action == "charsections")
        elif action == "char" and len(parts) == 1:
            await character_card(message, services, telegram_id, number(parts[0]))
        elif action == "chars" and len(parts) in {2, 3}:
            if len(parts) == 3 and parts[2] != "clear":
                raise ValueError("invalid character filter")
            await character_list(
                message, services, telegram_id, int(parts[0]), parts[1] == "1", "" if len(parts) == 3 else None
            )
        elif action in {"sources", "rsources"} and len(parts) == 1:
            await show_sources(message, services, telegram_id, number(parts[0]), action == "rsources")
        elif action == "village" and len(parts) == 2:
            await show_village(message, services, telegram_id, number(parts[0]), parts[1] == "1")
        elif action == "requests" and len(parts) == 1:
            await requests_list(message, services, telegram_id, int(parts[0]))
        elif action == "queue" and len(parts) == 3:
            await requests_list(
                message, services, telegram_id, int(parts[0]), True, parts[1], None if parts[2] == "all" else parts[2]
            )
        elif action == "req" and len(parts) == 1:
            await request_card(message, services, telegram_id, number(parts[0]))
        elif action == "cancelask" and len(parts) == 1:
            request = await services.requests.get_request(telegram_id=telegram_id, request_id=number(parts[0]))
            await send(
                message,
                card(
                    copy_text("application._route_callback.text_01"),
                    copy_text("application._route_callback.text_02", request_id=request.request_id),
                ),
                [
                    [
                        (copy_text("application._route_callback.text_03"), f"sw:cancel:{request.request_id}"),
                        (copy_text("application._route_callback.text_04"), f"sw:req:{request.request_id}"),
                    ]
                ],
            )
        elif action == "cancel" and len(parts) == 1:
            await services.requests.cancel_request(telegram_id=telegram_id, request_id=number(parts[0]))
            await request_card(message, services, telegram_id, number(parts[0]))
        elif action == "ledger" and len(parts) == 2:
            rows = await services.character_queries.list_wallet_transactions(
                telegram_id=telegram_id, character_id=number(parts[0]), cursor=int(parts[1]) - 1
            )
            body = "\n\n".join(
                copy_text(
                    "application._route_callback.text_05",
                    amount_ryo=row["amount_ryo"],
                    balance_before_ryo=row["balance_before_ryo"],
                    balance_after_ryo=row["balance_after_ryo"],
                    description=row["description"],
                )
                for row in rows
            ) or copy_text("application._route_callback.text_06")
            buttons = (
                [
                    [
                        (
                            copy_text("dossier_pages.dossier_page.text_02"),
                            f"sw:ledger:{parts[0]}:{rows[-1]['wallet_transaction_id']+1}",
                        )
                    ]
                ]
                if len(rows) == 10
                else []
            )
            buttons.append([(copy_text("application._route_callback.text_08"), f"sw:char:{parts[0]}")])
            await send(
                message,
                card(copy_text("application._route_callback.text_09"), body, icon=copy_text("icons.wallet")),
                buttons,
            )
        elif action == "posts" and len(parts) == 2:
            await show_posts(message, services, telegram_id, number(parts[0]), int(parts[1]) - 1)
        else:
            raise ValueError("unknown callback")
    except ApplicationValidationError:
        raise
    except (ValueError, IndexError, KeyError):
        await query.answer(copy_text("application._route_callback.text_10"), show_alert=True)
        return
    await query.answer()


def create_router():
    """Register the commands and private-chat handlers for the application."""
    router = Router(name="application")
    router.callback_query.register(on_callback, F.data.startswith("sw:"))
    router.message.register(show_world_map, F.chat.type == "private", Command("map"))
    router.message.register(show_world_map, F.chat.type == "private", F.text == copy_text("world_map.menu"))
    router.message.register(on_message)
    return router
