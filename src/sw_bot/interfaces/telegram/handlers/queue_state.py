"""Read durable queue filters without depending on Telegram navigation."""

from sw_bot.messages import text as copy_text

QUEUE_SORT_LABELS = {
    "auto": "По умолчанию",
    "decided": "Сначала недавно рассмотренные",
    "newest": copy_text("queue.sort.newest"),
    "oldest": copy_text("queue.sort.oldest"),
    "priority": copy_text("queue.sort.priority"),
}


async def queue_payload(services, telegram_id):
    """Recover queue settings from the queue or an active review editor."""
    state = await services.conversations.get(telegram_id=telegram_id)
    payload = {}
    if state is not None:
        payload = state.payload if state.step == "review_queue" else state.payload.get("_review_queue", {})
    return {"status": "auto", "sort": "auto", "offset": 0, "filters": {}, "filter_labels": {}, **payload}
