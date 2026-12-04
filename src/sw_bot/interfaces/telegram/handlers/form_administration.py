"""User permissions, village selection, and character search forms."""

from copy import deepcopy

from sw_bot.interfaces.telegram.controls import number
from sw_bot.interfaces.telegram.controls import send as say
from sw_bot.interfaces.telegram.style import card
from sw_bot.messages import text as copy_text

from .form_common import choose_state, lookup_choice, state_set
from .navigation import character_list, show_village
from .shinobipass import _status_text, show_user

ACTION_TITLES = {
    "block": copy_text("form_administration.text_01"),
    "unblock": copy_text("form_administration.text_02"),
    "grant": copy_text("form_administration.text_03"),
    "revoke": copy_text("form_administration.text_04"),
    "grant_questionnaire": copy_text("questionnaire.grant"),
    "revoke_questionnaire": copy_text("questionnaire.revoke"),
}


def user_identity(user):
    """Format a known Telegram account for the administration screens."""
    name = user.get("first_name") or user.get("username") or str(user["telegram_id"])
    return copy_text("form_administration.user_identity.text_01", name=name, telegram_id=user["telegram_id"])


async def users_list(message, services, telegram_id, cursor=0):
    """List users within the current administrator's scope."""
    users = await services.administration.list_users(telegram_id=telegram_id, cursor=cursor)
    rows = [[(f"{user.first_name or user.username or user.telegram_id}", f"sw:user:{user.user_id}")] for user in users]
    if len(users) == 10:
        rows.append([(copy_text("dossier_pages.dossier_page.text_02"), f"sw:users:{users[-1].user_id}")])
    await say(
        message,
        card(
            copy_text("form_administration.users_list.text_02"),
            (
                copy_text("form_administration.users_list.text_03")
                if users
                else copy_text("form_administration.users_list.text_04")
            ),
        ),
        rows,
    )


async def _choice_user_action(message, services, telegram_id, state, value):
    """Open the confirmation or village selection required by a user action."""
    data = deepcopy(state.payload)
    if value == "shinobipass":
        await show_user(message, services, telegram_id, data["user_id"])
        return
    if value in {"block", "unblock", "grant_questionnaire", "revoke_questionnaire"}:
        user = await services.administration.get_user(telegram_id=telegram_id, user_id=data["user_id"])
        await choose_state(
            message,
            services,
            telegram_id,
            "user_confirm",
            {**data, "operation": value},
            user_identity(user)
            + copy_text("form_administration._choice_user_action.text_01", value=ACTION_TITLES[value])
            + (
                copy_text("form_administration._choice_user_action.text_02")
                if value == "block"
                else copy_text("form_administration._choice_user_action.text_03") if value == "unblock" else ""
            ),
            [(copy_text("form_administration._choice_user_action.text_04"), True)],
            state,
            title=copy_text("form_administration._choice_user_action.text_05"),
        )
    else:
        await lookup_choice(
            message, services, telegram_id, {**data, "operation": value}, "village", "user_village", state
        )


async def _choice_village_view(message, services, telegram_id, _state, value):
    """Open the chosen village administration view."""
    await show_village(message, services, telegram_id, value, True)


async def _choice_user_village(message, services, telegram_id, state, value):
    """Bind a village to the pending user administration action."""
    data = deepcopy(state.payload)
    user = await services.administration.get_user(telegram_id=telegram_id, user_id=data["user_id"])
    village = await services.catalogs.get_entry(telegram_id=telegram_id, kind="village", entry_id=value)
    await choose_state(
        message,
        services,
        telegram_id,
        "user_confirm",
        {**data, "village_id": value},
        user_identity(user)
        + copy_text(
            "form_administration._choice_user_village.text_01",
            value=ACTION_TITLES[data["operation"]],
            name=village["name"],
        ),
        [(copy_text("form_administration._choice_user_action.text_04"), True)],
        state,
        title=copy_text("form_administration._choice_user_village.text_03"),
    )


async def _choice_user_confirm(message, services, telegram_id, state, _value):
    """Apply a confirmed change to the selected user's permissions."""
    data = deepcopy(state.payload)
    operation = data["operation"]
    method = {
        "block": services.administration.block_user,
        "unblock": services.administration.unblock_user,
        "grant": services.administration.grant_village_admin,
        "revoke": services.administration.revoke_village_admin,
        "grant_questionnaire": services.administration.grant_questionnaire_reviewer,
        "revoke_questionnaire": services.administration.revoke_questionnaire_reviewer,
    }[operation]
    kwargs = {"telegram_id": telegram_id, "user_id": data["user_id"]}
    if operation in {"grant", "revoke"}:
        kwargs["village_id"] = data["village_id"]
    await method(**kwargs)
    await services.conversations.clear(telegram_id=telegram_id)
    await say(
        message,
        card(
            copy_text("form_administration._choice_user_confirm.text_01"),
            copy_text("form_administration._choice_user_confirm.text_02"),
        ),
    )


async def _message_character_search(message, services, telegram_id, state, text):
    """Find visible characters using the search text entered by the administrator."""
    await character_list(message, services, telegram_id, archived=state.payload.get("archived", False), search=text)


async def handle_administration_callback(message, services, telegram_id, action, parts):
    """Dispatch user and character administration callbacks."""
    if action == "searchchars" and len(parts) <= 1:
        if parts and parts[0] not in {"0", "1"}:
            raise ValueError("invalid character filter")
        archived = parts == ["1"]
        current = await services.conversations.get(telegram_id=telegram_id)
        search = current.payload.get("search", "") if current and current.step == "character_browser" else ""
        await state_set(services, telegram_id, "character_search", {"archived": archived, "search": search})
        await say(
            message,
            card(
                copy_text("form_administration.handle_administration_callback.text_01"),
                copy_text("form_administration.handle_administration_callback.text_02"),
            ),
            [
                [
                    (
                        copy_text("form_administration.handle_administration_callback.text_03"),
                        f"sw:chars:0:{int(archived)}",
                    )
                ]
            ],
        )
    elif action == "users" and len(parts) == 1:
        await users_list(message, services, telegram_id, int(parts[0]))
    elif action == "villages" and (not parts):
        await lookup_choice(message, services, telegram_id, {}, "village", "village_view")
    elif action == "user" and len(parts) == 1:
        user = await services.administration.get_user(telegram_id=telegram_id, user_id=number(parts[0]))
        values = [
            (
                (copy_text("form_administration.text_02"), "unblock")
                if user["is_blocked"]
                else (copy_text("form_administration.text_01"), "block")
            ),
            (copy_text("form_administration.text_03"), "grant"),
        ]
        if user["villages"]:
            values.append((copy_text("form_administration.text_04"), "revoke"))
        questionnaire_action = "revoke_questionnaire" if user["is_questionnaire_reviewer"] else "grant_questionnaire"
        values.append((ACTION_TITLES[questionnaire_action], questionnaire_action))
        actor = await services.identity.get_actor(telegram_id=telegram_id)
        pass_line = ""
        if actor.is_superadmin:
            values.append(("SHINOBIPASS", "shinobipass"))
            status = await services.shinobipass.status(telegram_id=telegram_id, user_id=user["user_id"])
            pass_line = "\n\nSHINOBIPASS · " + _status_text(status)
        await choose_state(
            message,
            services,
            telegram_id,
            "user_action",
            {"user_id": number(parts[0])},
            user_identity(user)
            + (
                copy_text("form_administration.handle_administration_callback.text_08")
                if user["is_blocked"]
                else copy_text("form_administration.handle_administration_callback.text_09")
            )
            + copy_text("form_administration.handle_administration_callback.text_10")
            + (
                ", ".join(village["name"] for village in user["villages"])
                or copy_text("inventory_effects.compact_effect_blocks.text_02")
            )
            + (copy_text("questionnaire.assigned") if user["is_questionnaire_reviewer"] else "")
            + pass_line
            + copy_text("form_administration.handle_administration_callback.text_12"),
            values,
            title=copy_text("form_administration.handle_administration_callback.text_13"),
        )
    else:
        return False
    return True
