"""Time and audience rules shared by feature checks, readers and the outbox."""

from datetime import datetime, timezone
from urllib.parse import urlsplit

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.database import models as db
from sw_bot.modules.shinobipass.access import active_membership, aware, utcnow

Content = db.ShinobipassContent
User = db.TelegramUser
EVENT = "pass_publication"
AUDIENCES = {"admins": "Администраторы", "pass": "SHINOBIPASS", "all": "Все игроки"}


def due(now):
    """Match immediate posts and elapsed timers."""
    return sa.or_(Content.publish_at.is_(None), Content.publish_at <= now)


def audience_filter(audience):
    """Include automatic administrator benefits just like the rest of SHINOBIPASS."""
    if audience == "all":
        return sa.true()
    if audience == "admins":
        return sa.or_(User.is_superadmin, sa.exists(sa.select(1).where(db.VillageAdmin.user_id == User.user_id)))
    return active_membership(User.user_id)


def recipients(row):
    """Select only current, unblocked recipients."""
    audience = "all" if row["released_at"] else row["audience"]
    return sa.select(User.user_id).where(User.is_blocked.is_(False), audience_filter(audience))


async def can_read(operation, row):
    """Allow superadmins to review pending entries."""
    if operation.actor.is_superadmin:
        return True
    if row["publish_at"] and aware(row["publish_at"]) > utcnow():
        return False
    return (
        await operation.connection.execute(recipients(row).where(User.user_id == operation.actor.user_id))
    ).first() is not None


async def feature_enabled(operation, key):
    """Unpublished features are restricted to superadmins."""
    if operation.actor.is_superadmin:
        return True
    row = (
        (
            await operation.connection.execute(
                sa.select(Content.__table__).where(
                    Content.feature_key == key, Content.removed_at.is_(None), due(utcnow())
                )
            )
        )
        .mappings()
        .one_or_none()
    )
    return row is not None and await can_read(operation, row)


async def queue(connection, row):
    """Deduplicate by post and account across retries and public releases."""
    outbox = db.NotificationOutbox
    ids = (await connection.execute(recipients(row))).scalars().all()
    cid = row["content_id"]
    if ids:
        await connection.execute(
            insert(outbox).on_conflict_do_nothing(index_elements=[outbox.deduplication_key]),
            [
                {
                    "recipient_user_id": uid,
                    "event_type": EVENT,
                    "payload": {"content_id": cid},
                    "deduplication_key": f"{EVENT}:{cid}:{uid}",
                }
                for uid in ids
            ],
        )
    await connection.execute(sa.update(Content).where(Content.content_id == cid).values(queued_at=utcnow()))


async def queue_due(connection):
    """Claim elapsed timers and commit the outbox and timer together."""
    rows = (
        (
            await connection.execute(
                sa.select(Content.__table__)
                .where(Content.removed_at.is_(None), Content.queued_at.is_(None), due(utcnow()))
                .order_by(Content.content_id)
                .limit(10)
                .with_for_update(skip_locked=True)
            )
        )
        .mappings()
        .all()
    )
    for row in rows:
        await queue(connection, row)


async def delivery_content(connection, job):
    """Recheck visibility on each retry. Keep bodies out of the outbox."""
    row = (
        (
            await connection.execute(
                sa.select(Content.__table__).where(
                    Content.content_id == job.payload["content_id"], Content.removed_at.is_(None), due(utcnow())
                )
            )
        )
        .mappings()
        .one_or_none()
    )
    if (
        row is None
        or not (await connection.execute(recipients(row).where(User.telegram_id == job.telegram_id))).first()
    ):
        return None
    return {key: row[key] for key in ("title", "body", "entities")}


def schedule(value):
    """Store explicit instants in UTC."""
    if value is None:
        return None
    try:
        when = datetime.fromisoformat(value)
        if when.tzinfo is None:
            raise ValueError
        return when.astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError) as exc:
        raise ApplicationValidationError("Укажите дату и время публикации.") from exc


def validate_entities(text, entities):
    """Reject invalid UTF-16 boundaries and intersecting Telegram styles."""
    boundaries = {0}
    size = 0
    for char in text:
        size += 2 if ord(char) > 65535 else 1
        boundaries.add(size)
    if not isinstance(entities, list) or len(entities) > 100:
        raise ApplicationValidationError("Допустимо до 100 фрагментов оформления.")
    spans = []
    for item in entities:
        start, length = item.get("offset"), item.get("length")
        if (
            not all(isinstance(value, int) and not isinstance(value, bool) for value in (start, length))
            or length <= 0
            or start not in boundaries
            or start + length not in boundaries
        ):
            raise ApplicationValidationError("Проверьте границы выделения.")
        end = start + length
        kind = item.get("type")
        if kind == "text_link":
            _check_url(item.get("url") or "")
        for left, right, style in spans:
            if start >= right or left >= end:
                continue
            crosses = left < start < right < end or start < left < end < right
            if crosses or {style, kind} & {"code", "pre"} or style == kind == "text_link":
                raise ApplicationValidationError("Уберите пересечение стилей.")
        spans.append((start, end, kind))


def _check_url(value):
    """Keep Telegram deep links intact and reject malformed web links."""
    try:
        url = urlsplit(value)
        if url.scheme in ("https", "http", "tg") and url.hostname:
            return
        if url.scheme in ("mailto", "tel") and url.path:
            return
    except ValueError:
        pass
    raise ApplicationValidationError("Проверьте адрес ссылки.")
