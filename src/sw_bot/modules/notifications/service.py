"""Leased, at-least-once notification delivery outside game transactions."""

from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import and_, or_, select, update

from sw_bot.database.manager import PostgresConnectionManager
from sw_bot.database.models import (
    Character,
    CharacterModel,
    NotificationOutbox,
    Request,
    ShinobipassMembership,
    TelegramUser,
    VillageAdmin,
)
from sw_bot.modules.notifications import events
from sw_bot.modules.shinobipass import publications
from sw_bot.modules.shinobipass.access import membership_status, utcnow


@dataclass(frozen=True)
class Delivery:
    """Carry the routing data, payload and lease needed for one notification attempt."""

    outbox_id: int
    telegram_id: int
    request_id: int | None
    event_type: str
    payload: dict[str, Any]
    attempts: int
    lease_until: datetime


class PermanentDeliveryError(Exception):
    """The transport explicitly refuses this destination or message."""


class RetryableDeliveryError(Exception):
    """Report the minimum delay requested by the notification transport."""

    def __init__(self, retry_after_seconds: int):
        """Normalize a transport-requested delay to a nonnegative number of seconds."""
        super().__init__("Transport requested a delivery delay")
        self.retry_after_seconds = max(0, retry_after_seconds)


class NotificationService:
    """Claim committed events and settle each attempt under its original lease."""

    def __init__(self, connection_manager: PostgresConnectionManager):
        """Bind outbox operations to a transaction manager for short-lived leases."""
        self._manager = connection_manager

    async def schedule_current_terms(self) -> None:
        """Schedule still-active terms that predate notifications without replaying expired ones."""
        async with self._manager.transaction() as connection:
            terms = await connection.execute(
                select(ShinobipassMembership.user_id, ShinobipassMembership.expires_at).where(
                    ShinobipassMembership.expires_at > utcnow()
                )
            )
            for user_id, expires_at in terms:
                await events.enqueue_expiration(connection, user_id, expires_at)

    async def claim_batch(self, *, limit: int = 10) -> tuple[Delivery, ...]:
        """Lease available or expired jobs while skipping rows held by another worker."""
        now = datetime.now(timezone.utc)
        lease = now + timedelta(minutes=2)
        jobs = []
        async with self._manager.transaction() as connection:
            await publications.queue_due(connection)
            rows = (
                (
                    await connection.execute(
                        select(NotificationOutbox, TelegramUser.telegram_id)
                        .join(TelegramUser, TelegramUser.user_id == NotificationOutbox.recipient_user_id)
                        .where(
                            or_(
                                and_(NotificationOutbox.status == "pending", NotificationOutbox.available_at <= now),
                                and_(NotificationOutbox.status == "processing", NotificationOutbox.locked_until < now),
                            )
                        )
                        .order_by(NotificationOutbox.outbox_id)
                        .limit(min(50, max(1, limit)))
                        .with_for_update(skip_locked=True, of=NotificationOutbox)
                    )
                )
                .mappings()
                .all()
            )
            for row in rows:
                attempts = row["attempts"] + 1
                await connection.execute(
                    update(NotificationOutbox)
                    .where(NotificationOutbox.outbox_id == row["outbox_id"])
                    .values(status="processing", attempts=attempts, locked_until=lease)
                )
                jobs.append(
                    Delivery(
                        row["outbox_id"],
                        row["telegram_id"],
                        row["request_id"],
                        row["event_type"],
                        deepcopy(row["payload"]),
                        attempts,
                        lease,
                    )
                )
        return tuple(jobs)

    @staticmethod
    def _lease(job: Delivery):
        """Match only the active claim held by this delivery attempt."""
        return and_(
            NotificationOutbox.outbox_id == job.outbox_id,
            NotificationOutbox.status == "processing",
            NotificationOutbox.attempts == job.attempts,
            NotificationOutbox.locked_until == job.lease_until,
        )

    async def mark_delivered(self, job: Delivery) -> bool:
        """Record success if the worker still owns the job's original lease."""
        async with self._manager.transaction() as connection:
            result = await connection.execute(
                update(NotificationOutbox)
                .where(self._lease(job))
                .values(status="delivered", delivered_at=datetime.now(timezone.utc), locked_until=None, last_error=None)
            )
            return result.rowcount == 1

    async def schedule_retry(self, job: Delivery, error: Exception, *, permanent: bool = False) -> None:
        """Release the current lease and back off, or mark the job failed after its final attempt."""
        failed = permanent or job.attempts >= 8
        delay = max(
            min(3600, 5 * 2**job.attempts),
            error.retry_after_seconds if isinstance(error, RetryableDeliveryError) else 0,
        )
        async with self._manager.transaction() as connection:
            await connection.execute(
                update(NotificationOutbox)
                .where(self._lease(job))
                .values(
                    status="failed" if failed else "pending",
                    locked_until=None,
                    available_at=datetime.now(timezone.utc) + timedelta(seconds=delay),
                    last_error=type(error).__name__,
                )
            )

    async def deliver(self, job: Delivery, sender) -> bool:
        """Send outside the transaction and persist the transport outcome against the claim."""
        if job.event_type == publications.EVENT:
            async with self._manager.transaction() as connection:
                payload = await publications.delivery_content(connection, job)
            if payload is None:
                await self.schedule_retry(job, PermanentDeliveryError("Publication unavailable"), permanent=True)
                return False
            job = replace(job, payload=payload)
        if job.event_type == "questionnaire_submitted" and not await self._can_deliver_questionnaire(job):
            await self.schedule_retry(
                job, PermanentDeliveryError("Questionnaire review access expired"), permanent=True
            )
            return False
        if job.event_type in events.ACCESS_EVENTS and not await self._can_deliver_access(job):
            await self.schedule_retry(job, PermanentDeliveryError("Access notification is obsolete"), permanent=True)
            return False
        try:
            await sender(job)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            # Each transport failure settles its own job so the worker can continue the batch.
            await self.schedule_retry(job, exc, permanent=isinstance(exc, PermanentDeliveryError))
            return False
        return await self.mark_delivered(job)

    async def _can_deliver_access(self, job: Delivery) -> bool:
        """Recheck visibility and deadlines so queued messages match the current account."""
        async with self._manager.transaction() as connection:
            user = (
                await connection.execute(
                    select(TelegramUser.user_id, TelegramUser.is_superadmin)
                    .join(NotificationOutbox, NotificationOutbox.recipient_user_id == TelegramUser.user_id)
                    .where(self._lease(job), TelegramUser.is_blocked.is_(False))
                )
            ).one_or_none()
            if user is None:
                return False
            if job.event_type == events.ADMIN_GRANTED:
                village_id = job.payload.get("village_id")
                if village_id is None:
                    return user.is_superadmin
                grant = await connection.execute(
                    select(VillageAdmin.user_id).where(
                        VillageAdmin.user_id == user.user_id, VillageAdmin.village_id == village_id
                    )
                )
                return grant.scalar_one_or_none() is not None
            if job.event_type == events.MODEL_AVAILABLE:
                model = await connection.execute(
                    select(CharacterModel.character_id)
                    .join(Character, Character.character_id == CharacterModel.character_id)
                    .where(
                        CharacterModel.character_id == job.payload["character_id"],
                        CharacterModel.enabled.is_(True),
                        Character.user_id == user.user_id,
                        Character.status == "active",
                    )
                )
                return model.scalar_one_or_none() is not None
            status = await membership_status(connection, user.user_id)
            deadline = job.payload.get("expires_at")
            matches = status.expires_at is not None and status.expires_at.isoformat() == deadline
            if job.event_type == events.PASS_GRANTED:
                return status.source == "membership" and matches
            return not status.active and (matches or job.event_type == events.PASS_REVOKED and deadline is None)

    async def _can_deliver_questionnaire(self, job: Delivery) -> bool:
        """Keep pending links private when the recipient loses their review grant."""
        async with self._manager.transaction() as connection:
            match = await connection.execute(
                select(NotificationOutbox.outbox_id)
                .join(TelegramUser, TelegramUser.user_id == NotificationOutbox.recipient_user_id)
                .join(Request, Request.request_id == NotificationOutbox.request_id)
                .where(
                    self._lease(job),
                    TelegramUser.is_questionnaire_reviewer.is_(True),
                    TelegramUser.is_blocked.is_(False),
                    Request.request_type == "character_registration",
                    Request.status == "pending",
                )
            )
            return match.scalar_one_or_none() is not None

    async def run_once(self, sender) -> int:
        """Process a bounded batch and return the number of recorded successes."""
        delivered = 0
        for job in await self.claim_batch():
            delivered += int(await self.deliver(job, sender))
        return delivered
