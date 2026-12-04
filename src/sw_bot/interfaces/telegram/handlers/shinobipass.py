"""SHINOBIPASS status and audited manual term management in the existing bot."""

from uuid import uuid4

from aiogram.types import InlineKeyboardButton, WebAppInfo

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.interfaces.telegram.controls import number, send
from sw_bot.interfaces.telegram.style import card
from sw_bot.interfaces.telegram.text import in_workspace
from sw_bot.messages import text as copy_text

from .shinobipass_appearance import callback as appearance_callback
from .shinobipass_appearance import input_message as appearance_input
from .shinobipass_common import (
    begin,
    clear_form,
    configured_app_url,
    configured_model_url,
    confirmation,
    confirmation_rows,
    date_label,
    require_admin,
)
from .shinobipass_content import callback as content_callback
from .shinobipass_content import confirm as confirm_content
from .shinobipass_content import input_message as content_input


def _status_text(status):
    """Explain automatic free administrator access and independently granted deadlines."""
    if status.source == "administrator":
        return copy_text("shinobipass.admin_status")
    if status.active:
        return copy_text("shinobipass.active_status", expiry=date_label(status.expires_at))
    return copy_text("shinobipass.inactive_status")


async def show_home(message, services, telegram_id):
    """Show subscription benefits and the way to obtain access."""
    await clear_form(services, telegram_id)
    status = await services.shinobipass.status(telegram_id=telegram_id)
    rows = []
    target = configured_app_url("/app/player")
    if status.active and target and message.chat.type == "private" and not in_workspace():
        rows.append([InlineKeyboardButton(text=copy_text("shinobipass.player.open"), web_app=WebAppInfo(url=target))])
    rows.append([(copy_text("shinobipass.content"), "sw:pass:content:0")])
    current = await services.character_queries.get_current(telegram_id=telegram_id)
    if current:
        rows.append([(copy_text("shinobipass.appearance"), f"sw:pass:appearance:{current.character_id}")])
    actor = await services.identity.get_actor(telegram_id=telegram_id)
    if actor.is_superadmin:
        rows.append([(copy_text("shinobipass.manage_users"), "sw:users:0")])
    rows.append([(copy_text("common.back"), "sw:home")])
    await send(message, card("SHINOBIPASS", _status_text(status) + "\n\n" + copy_text("shinobipass.benefits")), rows)


async def show_user(message, services, telegram_id, user_id):
    """Expose term administration from a superadmin's existing user card."""
    await require_admin(services, telegram_id)
    status = await services.shinobipass.status(telegram_id=telegram_id, user_id=user_id)
    user = await services.administration.get_user(telegram_id=telegram_id, user_id=user_id)
    await clear_form(services, telegram_id)
    await send(
        message,
        card(
            "SHINOBIPASS",
            copy_text("shinobipass.user_status", telegram_id=user["telegram_id"], status=_status_text(status)),
        ),
        [
            [(copy_text("shinobipass.grant"), f"sw:pass:grant:{user_id}")],
            [(copy_text("shinobipass.revoke"), f"sw:pass:revoke:{user_id}")],
            [(copy_text("common.back"), f"sw:user:{user_id}")],
        ],
    )


async def _show_model_launch(message):
    """Resolve the viewer link again when the notification used a callback."""
    url = configured_model_url()
    label = copy_text("notifications.model.button")
    rows = [[InlineKeyboardButton(text=label, web_app=WebAppInfo(url=url))]] if url else []
    body = copy_text("notifications.model.open") if url else copy_text("notifications.model.no_app")
    await send(message, card(copy_text("notifications.model.title"), body), rows)


async def handle_callback(message, services, telegram_id, parts):
    """Validate callback shapes and dispatch to account, appearance and content use cases."""
    if not parts:
        await show_home(message, services, telegram_id)
        return
    action = parts[0]
    if action == "user" and len(parts) == 2:
        await show_user(message, services, telegram_id, number(parts[1]))
    elif action == "model" and len(parts) == 1:
        await _show_model_launch(message)
    elif action in {"grant", "revoke"} and len(parts) == 2:
        await require_admin(services, telegram_id)
        user_id = number(parts[1])
        await services.shinobipass.status(telegram_id=telegram_id, user_id=user_id)
        prompt = {
            "grant": copy_text("shinobipass.prompt.grant"),
            "revoke": copy_text("shinobipass.prompt.revoke"),
        }[action]
        await begin(
            services,
            telegram_id,
            "pass_membership_input",
            {"kind": action, "user_id": user_id, "operation_key": uuid4().hex},
            prompt=prompt,
        )
        await send(message, card("SHINOBIPASS", prompt), [[(copy_text("common.back"), f"sw:pass:user:{user_id}")]])
    elif action == "confirm":
        state = await confirmation(services, telegram_id, parts)
        if state.step == "pass_membership_confirm":
            await require_admin(services, telegram_id)
            data = state.payload
            method = services.shinobipass.grant if data["kind"] == "grant" else services.shinobipass.revoke
            kwargs = {key: data[key] for key in ("user_id", "reason", "operation_key")}
            if data["kind"] == "grant":
                kwargs["days"] = data["days"]
            await method(telegram_id=telegram_id, **kwargs)
            await show_user(message, services, telegram_id, data["user_id"])
        elif state.step in {"pass_publication_confirm", "pass_publication_action_confirm"}:
            await confirm_content(message, services, telegram_id, state)
        else:
            raise ValueError("invalid subscription action")
    elif await appearance_callback(message, services, telegram_id, parts):
        return
    elif await content_callback(message, services, telegram_id, parts):
        return
    else:
        raise ValueError("invalid subscription callback")


async def handle_message(message, services, telegram_id, state):
    """Consume only subscription-owned input states and keep other forms unchanged."""
    if state is None or not state.step.startswith("pass_"):
        return False
    if state.step == "pass_membership_input":
        await require_admin(services, telegram_id)
        value = message.text
        if not isinstance(value, str):
            raise ApplicationValidationError(copy_text("shinobipass.text_required"))
        data = {key: value for key, value in state.payload.items() if key != "_prompt"}
        if data["kind"] == "grant":
            pieces = value.strip().split(maxsplit=1)
            if (
                len(pieces) != 2
                or not pieces[0].isascii()
                or not pieces[0].isdecimal()
                or not 1 <= int(pieces[0]) <= 3650
            ):
                raise ApplicationValidationError(copy_text("shinobipass.prompt.grant"))
            data.update(days=int(pieces[0]), reason=pieces[1].strip())
        else:
            data["reason"] = value.strip()
        if not 1 <= len(data["reason"]) <= 500:
            raise ApplicationValidationError(copy_text("shinobipass.invalid_reason"))
        current = await begin(services, telegram_id, "pass_membership_confirm", data, previous=state)
        body = (
            copy_text("shinobipass.confirm_grant", user_id=data["user_id"], reason=data["reason"], days=data["days"])
            if data["kind"] == "grant"
            else copy_text("shinobipass.confirm_revoke", user_id=data["user_id"], reason=data["reason"])
        )
        await send(message, card("SHINOBIPASS", body), confirmation_rows(current, f"sw:pass:user:{data['user_id']}"))
    elif state.step == "pass_appearance_input":
        await appearance_input(message, services, telegram_id, state)
    elif state.step == "pass_publication_input":
        await content_input(message, services, telegram_id, state)
    else:
        await send(message, card("SHINOBIPASS", copy_text("shinobipass.confirm_pending")), confirmation_rows(state))
    return True
