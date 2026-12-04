"""Persistent, bounded review queue filter navigation."""

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.interfaces.telegram.controls import number, send, version_number
from sw_bot.interfaces.telegram.presentation import REQUEST_TITLES
from sw_bot.interfaces.telegram.style import card
from sw_bot.messages import text as copy_text

from .navigation import requests_list
from .queue_state import QUEUE_SORT_LABELS, queue_payload

QUEUE_ACTIONS = {"qfilters", "qfkind", "qfset", "qfreset", "qback", "qnext", "qsort"}
FILTER_FIELDS = {"type": "request_type", "village": "village_id", "submitter": "submitter_user_id"}
FILTER_TITLES = {
    "type": copy_text("queue_filters.text_01"),
    "village": copy_text("dossier_view._overview.text_02"),
    "submitter": copy_text("style.text_37"),
}
TYPE_TITLES = {**REQUEST_TITLES, "mission": copy_text("queue_filters.text_04")}


async def _store(services, telegram_id, payload):
    """Keep filter values durable across status and page callbacks."""
    await services.conversations.set(telegram_id=telegram_id, step="review_queue", payload=payload)


async def _choices(services, telegram_id, kind, payload, offset):
    """Fetch one page of choices without enumerating unrelated users."""
    if kind == "type":
        return [{"id": key, "label": value} for key, value in TYPE_TITLES.items()][offset : offset + 10]
    return await services.moderation.list_review_filter_options(
        telegram_id=telegram_id,
        kind=kind,
        status=None if payload["status"] in {"all", "auto"} else payload["status"],
        offset=offset,
        limit=10,
    )


async def _show_filters(message, services, telegram_id, payload):
    """Keep secondary controls on a dedicated filter screen."""
    await _store(services, telegram_id, payload)
    rows = [[(label, f"sw:qfkind:{kind}:0")] for kind, label in FILTER_TITLES.items()]
    rows += [
        [(copy_text("queue_filters._show_filters.text_01"), "sw:qfreset")],
        [(copy_text("form_review._review_controls.text_14"), "sw:qback")],
    ]
    await send(
        message,
        card(copy_text("queue_filters._show_filters.text_03"), copy_text("queue_filters._show_filters.text_04")),
        rows,
    )


async def handle_queue_callback(message, services, telegram_id, action, parts):
    """Route filters through services that recheck current reviewer permissions."""
    if action not in QUEUE_ACTIONS:
        return False
    payload = await queue_payload(services, telegram_id)
    if action == "qfilters" and not parts:
        await _show_filters(message, services, telegram_id, payload)
    elif action == "qsort" and not parts:
        rows = [[(label, f"sw:qsort:{sort}")] for sort, label in QUEUE_SORT_LABELS.items()]
        rows.append([(copy_text("form_review._review_controls.text_14"), "sw:qback")])
        await send(message, card(copy_text("queue.sort.title"), copy_text("queue.sort.description")), rows)
    elif action == "qsort" and len(parts) == 1 and parts[0] in QUEUE_SORT_LABELS:
        payload.update(sort=parts[0], offset=0)
        await _store(services, telegram_id, payload)
        await requests_list(message, services, telegram_id, queue=True, status=payload["status"])
    elif action == "qback" and not parts:
        await requests_list(
            message, services, telegram_id, offset=payload["offset"], queue=True, status=payload["status"]
        )
    elif action == "qnext" and not parts:
        from .form_review import review_card  # pylint: disable=import-outside-toplevel

        requests = await services.moderation.list_review_queue(
            telegram_id=telegram_id, status="pending", limit=1, **payload["filters"]
        )
        if requests:
            await review_card(message, services, telegram_id, requests[0].request_id)
        else:
            await requests_list(message, services, telegram_id, queue=True, status="pending")
    elif action == "qfreset" and not parts:
        payload.update(filters={}, filter_labels={}, offset=0)
        await _store(services, telegram_id, payload)
        await requests_list(message, services, telegram_id, queue=True, status=payload["status"])
    elif action in {"qfkind", "qfset"} and len(parts) == (2 if action == "qfkind" else 3):
        kind, page = parts[0], version_number(parts[1])
        if kind not in FILTER_FIELDS:
            raise ApplicationValidationError(copy_text("queue_filters.handle_queue_callback.text_01"))
        choices = await _choices(services, telegram_id, kind, payload, page)
        if action == "qfset":
            value = parts[2] if kind == "type" else number(parts[2])
            selected = next((item for item in choices if item["id"] == value), None)
            if selected is None:
                raise ApplicationValidationError(copy_text("queue_filters.handle_queue_callback.text_02"))
            payload["filters"] = {**payload["filters"], FILTER_FIELDS[kind]: value}
            payload["filter_labels"] = {**payload["filter_labels"], FILTER_FIELDS[kind]: selected["label"]}
            payload["offset"] = 0
            await _show_filters(message, services, telegram_id, payload)
        else:
            await _store(services, telegram_id, payload)
            rows = [[(item["label"][:64], f"sw:qfset:{kind}:{page}:{item['id']}")] for item in choices]
            pages = []
            if page:
                pages.append((copy_text("dossier_pages.dossier_page.text_01"), f"sw:qfkind:{kind}:{max(0, page - 10)}"))
            if len(choices) == 10:
                pages.append((copy_text("dossier_pages.dossier_page.text_02"), f"sw:qfkind:{kind}:{page + 10}"))
            if pages:
                rows.append(pages)
            rows.append([(copy_text("queue_filters.handle_queue_callback.text_05"), "sw:qfilters")])
            await send(
                message,
                card(
                    FILTER_TITLES[kind],
                    (
                        copy_text("form_catalog_admin.show_field.text_12")
                        if choices
                        else copy_text("queue_filters.handle_queue_callback.text_07")
                    ),
                ),
                rows,
            )
    else:
        return False
    return True
