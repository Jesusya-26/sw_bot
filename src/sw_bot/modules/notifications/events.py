"""Queue notifications in the originating transaction."""

from uuid import uuid4

from sqlalchemy.dialects.postgresql import insert

from sw_bot.database.models import NotificationOutbox
from sw_bot.modules.shinobipass.access import aware

ADMIN_GRANTED = "admin_granted"
PASS_GRANTED = "shinobipass_granted"
PASS_REVOKED = "shinobipass_revoked"
PASS_EXPIRED = "shinobipass_expired"
MODEL_AVAILABLE = "character_model_available"
TEAM_ROSTER_CHANGED = "team_roster_changed"
ACCESS_EVENTS = frozenset({ADMIN_GRANTED, PASS_GRANTED, PASS_REVOKED, PASS_EXPIRED, MODEL_AVAILABLE})


async def enqueue_event(connection, user_id, event, payload, *, available_at=None):
    """Insert one event, deduplicating scheduled expiry by the recipient and exact term."""
    values = {
        "recipient_user_id": user_id,
        "event_type": event,
        "payload": payload,
        "deduplication_key": f"{event}:{uuid4().hex}",
    }
    if available_at is not None:
        deadline = aware(available_at)
        values.update(available_at=deadline, deduplication_key=f"{event}:{user_id}:{deadline.isoformat()}")
    await connection.execute(
        insert(NotificationOutbox)
        .values(**values)
        .on_conflict_do_nothing(index_elements=[NotificationOutbox.deduplication_key])
    )


async def enqueue_expiration(connection, user_id, expires_at):
    """Schedule an expiry notification at the end of the specific term."""
    deadline = aware(expires_at)
    await enqueue_event(connection, user_id, PASS_EXPIRED, {"expires_at": deadline.isoformat()}, available_at=deadline)
