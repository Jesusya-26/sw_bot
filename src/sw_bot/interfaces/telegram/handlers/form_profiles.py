"""Player post submission and character profile forms."""

from copy import deepcopy

from sw_bot.application.errors import ConflictError
from sw_bot.interfaces.telegram.controls import number
from sw_bot.interfaces.telegram.controls import send as say
from sw_bot.interfaces.telegram.style import card
from sw_bot.messages import text as copy_text
from sw_bot.modules.characters.profile_links import (
    first_origin_post,
    normalize_origin_post_urls,
    normalize_questionnaire_url,
)
from sw_bot.modules.workflow.contracts import parse_post_links, post_links
from sw_bot.shared.errors.common import AccessDeniedError

from .change_input import effect_menu
from .form_common import (
    DISPLAY,
    LABELS,
    OPTIONS,
    choose_state,
    describe,
    finish_post_draft,
    lookup_choice,
    review_input_controls,
    state_set,
    typed_value,
)
from .navigation import named_profile, request_card


async def profile_fields(message, services, telegram_id, state):
    """Show the profile fields available for editing in the current request."""
    payload = state.payload
    fields = (
        ["name", "age", "height_cm", "weight_kg", "questionnaire_url", "origin_post_urls"]
        if payload["mode"] == "profile"
        else ["rank_id", "clan_id", "status"]
    )
    actor = await services.identity.get_actor(telegram_id=telegram_id)
    if payload["mode"] == "status" and actor.is_superadmin:
        fields.append("village_id")
    values = [(LABELS[field], field) for field in fields] + [
        (copy_text("form_batch_changes._input.text_02"), "confirm")
    ]
    await choose_state(
        message,
        services,
        telegram_id,
        "profile_field",
        payload,
        (
            copy_text("form_profiles.profile_fields.text_02")
            + describe(await named_profile(services, telegram_id, payload["changes"]))
            if payload.get("changes")
            else copy_text("form_profiles.profile_fields.text_03")
        ),
        values,
        state,
        title=(
            copy_text("form_profiles.profile_fields.text_04")
            if payload["mode"] == "profile"
            else copy_text("form_profiles.profile_fields.text_05")
        ),
    )


async def _choice_post_type(message, services, telegram_id, state, value):
    """Start a post submission using the selected post kind."""
    data = deepcopy(state.payload)
    updated = await state_set(services, telegram_id, "post_url", {**data, "post_type": value}, state)
    await say(
        message,
        card(
            copy_text("form_profiles._choice_post_type.text_01"), copy_text("form_profiles._choice_post_type.text_02")
        ),
        review_input_controls(updated),
    )


async def _choice_post_confirm(message, services, telegram_id, state, value):
    """Submit the post once its entered values are confirmed."""
    data = deepcopy(state.payload)
    if isinstance(value, dict) and "use_draft" in value:
        saved = await services.conversations.get_character_draft(
            telegram_id=telegram_id, character_id=data["character_id"], mode="proposal"
        )
        if saved is None or [saved.draft_id, saved.revision] != value["use_draft"]:
            raise ConflictError(copy_text("application._cancel_input.text_01"))
        data.update(
            effects=deepcopy(saved.payload["effects"]),
            description=saved.payload.get("description"),
            _post_proposal_source=value["use_draft"],
            change_input="message",
        )
        await effect_menu(message, services, telegram_id, data, state)
        return
    if value == "changes":
        await effect_menu(
            message, services, telegram_id, {**data, "mode": "post", "effects": data.get("effects", [])}, state
        )
        return
    request = await services.posts.submit_post(
        telegram_id=telegram_id,
        character_id=data["character_id"],
        url=post_links(data),
        post_type=data["post_type"],
        submission_key=f"telegram:{state.draft_id}",
        recipient_user_ids=data.get("recipient_user_ids"),
    )
    await finish_post_draft(services, telegram_id, state)
    await request_card(message, services, telegram_id, request.request_id)


async def _choice_profile_field(message, services, telegram_id, state, value):
    """Open the input method for the selected character profile field."""
    data = deepcopy(state.payload)
    if value == "confirm":
        dossier = await services.character_queries.get_dossier(
            telegram_id=telegram_id, character_id=data["character_id"], sections=("profile",)
        )
        before = {field: dossier.sections["profile"].get(field) for field in data["changes"]}
        await choose_state(
            message,
            services,
            telegram_id,
            "profile_confirm",
            data,
            copy_text("form_profiles._choice_profile_field.text_01")
            + copy_text("form_profiles._choice_profile_field.text_02")
            + describe(await named_profile(services, telegram_id, before))
            + copy_text("form_profiles._choice_profile_field.text_03")
            + describe(await named_profile(services, telegram_id, data["changes"])),
            [(copy_text("form_effects._change_confirmation.text_04"), True)]
            + (
                [(copy_text("changes.profile.more"), "fields")]
                if data.get("_return_to") and data["mode"] == "profile"
                else []
            ),
            state,
            title=copy_text("form_profiles._choice_profile_field.text_05"),
        )
    elif value in {"rank_id", "clan_id", "village_id"}:
        await lookup_choice(
            message,
            services,
            telegram_id,
            {**data, "field": value},
            value.removesuffix("_id"),
            "profile_catalog",
            state,
        )
    elif value == "status":
        await choose_state(
            message,
            services,
            telegram_id,
            "profile_catalog",
            {**data, "field": value},
            copy_text("form_profiles._choice_profile_field.text_06"),
            [(DISPLAY[option], option) for option in OPTIONS["status"]],
            state,
            title=copy_text("form_profiles._choice_profile_field.text_07"),
        )
    else:
        updated = await state_set(services, telegram_id, "profile_text", {**data, "field": value}, state)
        dossier = await services.character_queries.get_dossier(
            telegram_id=telegram_id, character_id=data["character_id"], sections=("profile",)
        )
        current = data["changes"].get(value, dossier.sections["profile"].get(value))
        if value == "origin_post_urls":
            current = first_origin_post(current)
        await say(
            message,
            card(
                LABELS[value],
                copy_text("form_profiles._choice_profile_field.text_08", value=describe(current))
                + (
                    copy_text("form_profiles._choice_profile_field.text_09")
                    if value == "origin_post_urls"
                    else (
                        copy_text("form_profiles._choice_profile_field.text_10")
                        if value == "questionnaire_url"
                        else copy_text("form_profiles._choice_profile_field.text_11")
                    )
                )
                + copy_text("form_profiles._choice_profile_field.text_12"),
            ),
            review_input_controls(updated),
        )


async def _choice_profile_catalog(message, services, telegram_id, state, value):
    """Store the chosen catalog reference for the pending profile change."""
    data = deepcopy(state.payload)
    data["changes"][data["field"]] = value
    changed = await state_set(services, telegram_id, "profile_field", data, state)
    await profile_fields(message, services, telegram_id, changed)


async def _choice_profile_confirm(message, services, telegram_id, state, value):
    """Send the reviewed profile edits as a character change request."""
    data = deepcopy(state.payload)
    if value == "fields":
        await profile_fields(message, services, telegram_id, state)
        return
    method = (
        services.workflow.submit_status_change if data["mode"] == "status" else services.workflow.submit_profile_change
    )
    request = await method(
        telegram_id=telegram_id,
        character_id=data["character_id"],
        changes=data["changes"],
        submission_key=f"telegram:{state.draft_id}",
        recipient_user_ids=data.get("recipient_user_ids"),
    )
    await services.conversations.clear(telegram_id=telegram_id, previous=state)
    restored = await services.conversations.get_character_draft(
        telegram_id=telegram_id, character_id=data["character_id"], mode="proposal"
    )
    await request_card(message, services, telegram_id, request.request_id)
    if restored:
        await say(
            message,
            card(
                copy_text("form_profiles._choice_profile_confirm.text_01"),
                copy_text("form_profiles._choice_profile_confirm.text_02"),
            ),
            [[(copy_text("form_profiles._choice_profile_confirm.text_03"), f"sw:changes:{data['character_id']}")]],
        )


async def _message_post_url(message, services, telegram_id, state, text):
    """Validate pasted post links and advance the confirmation flow."""
    data = deepcopy(state.payload)
    data["post_urls"] = parse_post_links(text, data["post_type"])
    await _post_confirmation(message, services, telegram_id, state, data)


async def _post_confirmation(message, services, telegram_id, state, data):
    """Offer independent post submission and reuse when a matching draft has effects."""
    if not data.get("post_urls") and data.get("url"):
        data["post_urls"] = parse_post_links(data["url"], data["post_type"])
    saved = await services.conversations.get_character_draft(
        telegram_id=telegram_id, character_id=data["character_id"], mode="proposal"
    )
    values = [
        (copy_text("form_profiles._message_post_url.text_03"), True),
        (copy_text("form_profiles._message_post_url.text_04"), "changes"),
    ]
    if saved and saved.payload.get("effects"):
        values.append((copy_text("changes.post.use_draft"), {"use_draft": [saved.draft_id, saved.revision]}))
    await choose_state(
        message,
        services,
        telegram_id,
        "post_confirm",
        data,
        copy_text("form_profiles._message_post_url.text_01")
        + "\n".join(post_links(data))
        + copy_text("form_profiles._message_post_url.text_02"),
        values,
        state,
        title=copy_text("form_profiles._message_post_url.text_05"),
    )


async def _message_profile_text(message, services, telegram_id, state, text):
    """Convert the entered profile value and show the next form step."""
    data = deepcopy(state.payload)
    field = data["field"]
    if field == "questionnaire_url":
        value = normalize_questionnaire_url(None if text.strip() == "—" else text.strip())
    elif field == "origin_post_urls":
        value = normalize_origin_post_urls(
            [] if text.strip() == "—" else [line.strip() for line in text.splitlines() if line.strip()],
            required=True,
            single=True,
        )
    else:
        value = typed_value(field, text)
    data["changes"][field] = value
    if data.get("_return_to") and data["mode"] == "profile":
        changed = await state_set(services, telegram_id, "profile_field", data, state)
        await _choice_profile_field(message, services, telegram_id, changed, "confirm")
        return
    changed = await state_set(services, telegram_id, "profile_field", data, state)
    await profile_fields(message, services, telegram_id, changed)


async def handle_character_callback(message, services, telegram_id, action, parts, *, return_to=None, field=None):
    """Dispatch character editing, profile and post form callbacks."""
    if action in {"profile", "status", "adjust", "postnew"} and len(parts) == 1:
        character_id = number(parts[0])
        dossier = await services.character_queries.get_dossier(
            telegram_id=telegram_id, character_id=character_id, sections=()
        )
        mode = "post" if action == "postnew" else action
        if action in {"status", "adjust"}:
            actor = await services.identity.get_actor(telegram_id=telegram_id)
            if not (actor.is_superadmin or dossier.village_id in actor.admin_village_ids):
                raise AccessDeniedError(character_id, "character_edit")
        saved = await services.conversations.get_character_draft(
            telegram_id=telegram_id, character_id=character_id, mode=mode
        )
        payload = deepcopy(saved.payload) if saved else {"character_id": character_id, "mode": mode}
        payload.pop("_suspended_proposal", None)
        payload["mode"] = mode
        if return_to:
            payload["_return_to"] = return_to
        if action == "postnew":
            current = await services.character_queries.get_current(telegram_id=telegram_id)
            if current is None or current.character_id != character_id:
                raise AccessDeniedError(character_id, "post_submission")
            payload["_return_to"] = f"sw:posts:{character_id}:1"
            if payload.get("effects"):
                await effect_menu(message, services, telegram_id, payload)
                return True
            if post_links(payload):
                await _post_confirmation(message, services, telegram_id, None, payload)
                return True
            await choose_state(
                message,
                services,
                telegram_id,
                "post_type",
                payload,
                copy_text("form_profiles.handle_character_callback.post_type_hint"),
                [
                    (copy_text("form_profiles.handle_character_callback.text_02"), "solo"),
                    (copy_text("form_profiles.handle_character_callback.text_03"), "co_role"),
                ],
                title=copy_text("form_profiles.handle_character_callback.text_04"),
            )
        elif action == "adjust":
            await effect_menu(message, services, telegram_id, {"effects": [], **payload})
        else:
            proposal = await services.conversations.get_character_draft(
                telegram_id=telegram_id, character_id=character_id, mode="proposal"
            )
            payload["_has_proposal"] = proposal is not None
            state = await state_set(services, telegram_id, "profile_field", {"changes": {}, **payload})
            if field == "clan_id" and action == "status":
                await _choice_profile_field(message, services, telegram_id, state, field)
            else:
                await profile_fields(message, services, telegram_id, state)
    else:
        return False
    return True
