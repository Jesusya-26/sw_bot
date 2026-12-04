"""Browse protected publications and confirm superadmin publication and release actions."""

from uuid import uuid4

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.interfaces.telegram.controls import number, send, version_number
from sw_bot.interfaces.telegram.style import card
from sw_bot.messages import text as copy_text

from .shinobipass_common import begin, clear_form, confirmation_rows, require_admin


async def listing(message, services, telegram_id, offset=0):
    """Show only public titles before a protected publication is opened."""
    await clear_form(services, telegram_id)
    entries = await services.shinobipass.content.list(telegram_id=telegram_id, offset=offset)
    rows = [
        [(("🔒 " if entry["locked"] else "") + entry["title"], f"sw:pass:post:{entry['content_id']}")]
        for entry in entries
    ]
    if len(entries) == 10:
        rows.append([(copy_text("dossier_pages.dossier_page.text_02"), f"sw:pass:content:{offset + 10}")])
    actor = await services.identity.get_actor(telegram_id=telegram_id)
    if actor.is_superadmin:
        rows.extend(
            [
                [(copy_text("shinobipass.new_exclusive"), "sw:pass:new:exclusive")],
                [(copy_text("shinobipass.new_early"), "sw:pass:new:early_access")],
            ]
        )
    rows.append([(copy_text("common.back"), "sw:pass")])
    await send(
        message,
        card(
            copy_text("shinobipass.content"),
            copy_text("shinobipass.content_intro") if entries else copy_text("shinobipass.no_content"),
        ),
        rows,
    )


async def post(message, services, telegram_id, content_id):
    """Load a body only through the membership-authorized read service."""
    entry = await services.shinobipass.content.get(telegram_id=telegram_id, content_id=content_id)
    await clear_form(services, telegram_id)
    rows = []
    actor = await services.identity.get_actor(telegram_id=telegram_id)
    if actor.is_superadmin:
        if entry["kind"] == "early_access" and entry["released_at"] is None:
            rows.append([(copy_text("shinobipass.release"), f"sw:pass:release:{content_id}")])
        rows.append([(copy_text("shinobipass.remove_content"), f"sw:pass:remove:{content_id}")])
    rows.append([(copy_text("common.back"), "sw:pass:content:0")])
    await send(message, card(entry["title"], entry["body"]), rows)


async def callback(message, services, telegram_id, parts):
    """Authorize management before collecting text or presenting confirmation buttons."""
    action = parts[0]
    if action == "content" and len(parts) in (1, 2):
        await listing(message, services, telegram_id, version_number(parts[1]) if len(parts) == 2 else 0)
    elif action == "post" and len(parts) == 2:
        await post(message, services, telegram_id, number(parts[1]))
    elif action == "new" and len(parts) == 2 and parts[1] in {"exclusive", "early_access"}:
        await require_admin(services, telegram_id)
        prompt = {
            "exclusive": copy_text("shinobipass.prompt.exclusive"),
            "early_access": copy_text("shinobipass.prompt.early_access"),
        }[parts[1]]
        await begin(
            services,
            telegram_id,
            "pass_publication_input",
            {"kind": parts[1], "operation_key": uuid4().hex},
            prompt=prompt,
        )
        await send(
            message, card(copy_text("shinobipass.content"), prompt), [[(copy_text("common.back"), "sw:pass:content:0")]]
        )
    elif action in {"release", "remove"} and len(parts) == 2:
        await require_admin(services, telegram_id)
        entry = await services.shinobipass.content.get(telegram_id=telegram_id, content_id=number(parts[1]))
        if action == "release" and entry["kind"] != "early_access":
            raise ApplicationValidationError(copy_text("shinobipass.not_early_content"))
        state = await begin(
            services,
            telegram_id,
            "pass_publication_action_confirm",
            {"action": action, "content_id": entry["content_id"]},
        )
        await send(
            message,
            card(
                {
                    "release": copy_text("shinobipass.release_confirmation"),
                    "remove": copy_text("shinobipass.remove_confirmation"),
                }[action],
                (
                    copy_text("shinobipass.release_description", title=entry["title"])
                    if action == "release"
                    else copy_text("shinobipass.remove_description", title=entry["title"])
                ),
            ),
            confirmation_rows(state, f"sw:pass:post:{entry['content_id']}"),
        )
    else:
        return False
    return True


async def input_message(message, services, telegram_id, state):
    """Preview the exact literal publication before any member can see it."""
    await require_admin(services, telegram_id)
    if not isinstance(message.text, str):
        raise ApplicationValidationError(copy_text("shinobipass.text_required"))
    lines = message.text.splitlines()
    early = state.payload["kind"] == "early_access"
    if len(lines) < (3 if early else 2):
        raise ApplicationValidationError(copy_text("shinobipass.invalid_content"))
    title = lines[1 if early else 0].strip()
    body = "\n".join(lines[2 if early else 1 :]).strip()
    data = {**state.payload, "title": title, "body": body, "feature_key": lines[0].strip() if early else None}
    data.pop("_prompt", None)
    if not title or len(title) > 160 or not body or len(body) > 16000:
        raise ApplicationValidationError(copy_text("shinobipass.invalid_content"))
    current = await begin(services, telegram_id, "pass_publication_confirm", data, previous=state)
    await send(
        message,
        card(copy_text("shinobipass.publication_preview", title=title), body),
        confirmation_rows(current, "sw:pass:content:0"),
    )


async def confirm(message, services, telegram_id, state):
    """Publish or change availability only from a revision-checked stored form."""
    await require_admin(services, telegram_id)
    data = state.payload
    if state.step == "pass_publication_confirm":
        entry = await services.shinobipass.content.publish(
            telegram_id=telegram_id,
            **{key: data[key] for key in ("title", "body", "kind", "operation_key", "feature_key")},
        )
        await post(message, services, telegram_id, entry["content_id"])
    else:
        method = (
            services.shinobipass.content.release if data["action"] == "release" else services.shinobipass.content.remove
        )
        await method(telegram_id=telegram_id, content_id=data["content_id"])
        await listing(message, services, telegram_id)
