"""Browse protected publications and confirm superadmin publication and release actions."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.interfaces.telegram.controls import number, send, version_number
from sw_bot.interfaces.telegram.presentation import inline
from sw_bot.interfaces.telegram.publication_text import clipped
from sw_bot.interfaces.telegram.publication_text import parts as message_parts
from sw_bot.interfaces.telegram.publication_text import units
from sw_bot.interfaces.telegram.style import card
from sw_bot.interfaces.telegram.text import in_workspace
from sw_bot.messages import text as copy_text
from sw_bot.modules.shinobipass.access import aware, utcnow
from sw_bot.modules.shinobipass.publications import AUDIENCES

from .shinobipass_common import begin, clear_form, confirmation_rows, require_admin

MOSCOW = timezone(timedelta(hours=3))


def _pending(entry):
    """Mark scheduled posts in the management list."""
    return entry.get("publish_at") and aware(entry["publish_at"]) > utcnow()


async def _show(message, entry, rows):
    """Use source entities in chat without passing them through card styling."""
    if in_workspace():
        await send(message, card(entry["title"], entry["body"]), rows)
        return
    chunks = list(message_parts(entry))
    for index, (text, entities) in enumerate(chunks):
        await message.answer(
            text, entities=entities, parse_mode=None, reply_markup=inline(rows) if index == len(chunks) - 1 else None
        )


async def listing(message, services, telegram_id, offset=0):
    """Show only public titles before a protected publication is opened."""
    await clear_form(services, telegram_id)
    entries = await services.shinobipass.content.list(telegram_id=telegram_id, offset=offset)
    rows = [
        [
            (
                ("🕓 " if _pending(entry) else "🔒 " if entry["locked"] else "") + entry["title"],
                f"sw:pass:post:{entry['content_id']}",
            )
        ]
        for entry in entries
    ]
    if len(entries) == 10:
        rows.append([(copy_text("dossier_pages.dossier_page.text_02"), f"sw:pass:content:{offset + 10}")])
    actor = await services.identity.get_actor(telegram_id=telegram_id)
    if actor.is_superadmin:
        rows.extend(
            [
                [(copy_text("shinobipass.new_exclusive"), "sw:pass:audience:exclusive")],
                [(copy_text("shinobipass.new_early"), "sw:pass:audience:early_access")],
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
        if _pending(entry):
            await send(
                message,
                "Запланировано на "
                + aware(entry["publish_at"]).astimezone(MOSCOW).strftime("%d.%m.%Y %H:%M МСК")
                + " · "
                + AUDIENCES[entry["audience"]],
            )
        elif entry["kind"] == "early_access" and entry["released_at"] is None and entry["audience"] != "all":
            rows.append([(copy_text("shinobipass.release"), f"sw:pass:release:{content_id}")])
        rows.append([(copy_text("shinobipass.remove_content"), f"sw:pass:remove:{content_id}")])
    rows.append([(copy_text("common.back"), "sw:pass:content:0")])
    await _show(message, entry, rows)


async def callback(message, services, telegram_id, parts):
    """Authorize management before collecting text or presenting confirmation buttons."""
    action = parts[0]
    if action == "content" and len(parts) in (1, 2):
        await listing(message, services, telegram_id, version_number(parts[1]) if len(parts) == 2 else 0)
    elif action == "post" and len(parts) == 2:
        await post(message, services, telegram_id, number(parts[1]))
    elif action == "audience" and len(parts) == 2 and parts[1] in {"exclusive", "early_access"}:
        await require_admin(services, telegram_id)
        rows = [
            [(label, f"sw:pass:new:{parts[1]}:{key}:now"), ("🕓 По таймеру", f"sw:pass:new:{parts[1]}:{key}:later")]
            for key, label in AUDIENCES.items()
        ]
        rows.append([(copy_text("common.back"), "sw:pass:content:0")])
        await send(
            message,
            "Кому отправить материал? Слева — сразу после подтверждения, справа — по московскому времени. "
            "У администраторов есть SHINOBIPASS.",
            rows,
        )
    elif action == "new" and len(parts) in (2, 4) and parts[1] in {"exclusive", "early_access"}:
        await require_admin(services, telegram_id)
        audience, mode = parts[2:] if len(parts) == 4 else ("pass", "now")
        if audience not in AUDIENCES or mode not in {"now", "later"}:
            raise ValueError("Invalid publication choice")
        prompt = {
            "exclusive": copy_text("shinobipass.prompt.exclusive"),
            "early_access": copy_text("shinobipass.prompt.early_access"),
        }[parts[1]]
        prompt = AUDIENCES[audience] + " · " + prompt
        if parts[1] == "early_access":
            prompt += " Для SWAY используйте ключ sway."
        if mode == "later":
            prompt += "\n\nПервой строкой добавьте дату и время в формате ДД.ММ.ГГГГ ЧЧ:ММ (МСК)."
        await begin(
            services,
            telegram_id,
            "pass_publication_input",
            {"audience": audience, "later": mode == "later", "kind": parts[1], "operation_key": uuid4().hex},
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
    text = message.text
    data = {**state.payload}
    data.setdefault("audience", "pass")
    when = None
    if data.pop("later", False):
        date, _, text = text.partition("\n")
        try:
            when = datetime.strptime(date.strip(), "%d.%m.%Y %H:%M").replace(tzinfo=MOSCOW)
            if when <= utcnow():
                raise ValueError
        except ValueError as exc:
            raise ApplicationValidationError("Нужна будущая дата в формате ДД.ММ.ГГГГ ЧЧ:ММ (МСК).") from exc
    key = None
    if data["kind"] == "early_access":
        key, _, text = text.partition("\n")
        key = key.strip()
    title, _, body = text.partition("\n")
    spans = [e.model_dump(mode="json", exclude_none=True) for e in getattr(message, "entities", None) or []]
    data.update(
        title=title,
        body=body,
        feature_key=key,
        publish_at=when.isoformat() if when else None,
        entities=clipped(spans, units(message.text) - units(text), units(message.text)),
    )
    data.pop("_prompt", None)
    if not title.strip() or len(title) > 160 or not body.strip() or len(body) > 16000:
        raise ApplicationValidationError(copy_text("shinobipass.invalid_content"))
    current = await begin(services, telegram_id, "pass_publication_confirm", data, previous=state)
    timing = when.strftime("%d.%m.%Y %H:%M МСК") if when else "сразу после подтверждения"
    await send(message, "Предпросмотр · " + AUDIENCES[data["audience"]] + " · " + timing + (" · " + key if key else ""))
    await _show(message, data, confirmation_rows(current, "sw:pass:content:0"))


async def confirm(message, services, telegram_id, state):
    """Publish or change availability only from a revision-checked stored form."""
    await require_admin(services, telegram_id)
    data = state.payload
    if state.step == "pass_publication_confirm":
        await services.shinobipass.content.publish(
            telegram_id=telegram_id,
            **{
                key: data[key]
                for key in (
                    "title",
                    "body",
                    "kind",
                    "operation_key",
                    "feature_key",
                    "audience",
                    "publish_at",
                    "entities",
                )
                if key in data
            },
        )
        await send(message, "Публикация запланирована." if data.get("publish_at") else "Материал в очереди отправки.")
        await listing(message, services, telegram_id)
    else:
        method = (
            services.shinobipass.content.release if data["action"] == "release" else services.shinobipass.content.remove
        )
        await method(telegram_id=telegram_id, content_id=data["content_id"])
        await listing(message, services, telegram_id)
