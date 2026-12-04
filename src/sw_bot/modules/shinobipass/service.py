"""Provider-independent membership administration with user-locked renewal."""

from datetime import timedelta

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.messages import text as copy_text
from sw_bot.modules.notifications.events import PASS_GRANTED, PASS_REVOKED, enqueue_event, enqueue_expiration
from sw_bot.modules.shinobipass.access import membership_status, utcnow
from sw_bot.modules.shinobipass.appearance import AppearanceService
from sw_bot.modules.shinobipass.content import PassContentService
from sw_bot.shared.errors.common import AccessDeniedError, EntityNotFoundById


class ShinobipassService:
    """Resolve all benefits from the same current account membership."""

    def __init__(self, operations: OperationFactory):
        """Share the existing application transaction and identity boundary."""
        self._operations = operations
        self.appearance = AppearanceService(operations)
        self.content = PassContentService(operations)

    async def status(self, *, telegram_id: int, user_id: int | None = None):
        """Read one's own term, or inspect another account as superadmin."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            target = operation.actor.user_id if user_id is None else user_id
            if target != operation.actor.user_id and not operation.actor.is_superadmin:
                raise AccessDeniedError(operation.actor.user_id, "shinobipass")
            return await membership_status(operation.connection, target)

    # The authenticated identity and deduplication key belong to this explicit command boundary.
    # pylint: disable-next=too-many-arguments
    async def grant(self, *, telegram_id: int, user_id: int, days: int, reason: str, operation_key: str):
        """Extend from the later of now and the current independently granted expiry."""
        if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 3650:
            raise ApplicationValidationError(copy_text("shinobipass.invalid_days"))
        return await self._change(telegram_id, user_id, "grant", days, reason, operation_key)

    async def revoke(self, *, telegram_id: int, user_id: int, reason: str, operation_key: str):
        """End the independent term; automatic administrator access remains role-bound."""
        return await self._change(telegram_id, user_id, "revoke", 0, reason, operation_key)

    async def _change(self, telegram_id, user_id, kind, days, reason, operation_key):
        """Serialize one auditable command against the target account."""
        # pylint: disable=too-many-arguments,too-many-positional-arguments
        if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 500:
            raise ApplicationValidationError(copy_text("shinobipass.invalid_reason"))
        if not isinstance(operation_key, str) or not 1 <= len(operation_key) <= 128:
            raise ApplicationValidationError(copy_text("shinobipass.invalid_key"))
        reason = reason.strip()
        async with self._operations.by_telegram_id(telegram_id) as operation:
            conn, actor = operation.connection, operation.actor
            if not actor.is_superadmin:
                raise AccessDeniedError(actor.user_id, "shinobipass")
            if (
                await conn.execute(
                    sa.select(db.TelegramUser.user_id).where(db.TelegramUser.user_id == user_id).with_for_update()
                )
            ).first() is None:
                raise EntityNotFoundById(user_id, "user")
            previous = (
                (
                    await conn.execute(
                        sa.select(db.ShinobipassAction.__table__).where(
                            db.ShinobipassAction.operation_key == operation_key
                        )
                    )
                )
                .mappings()
                .one_or_none()
            )
            if previous is not None:
                if any(
                    previous[key] != value
                    for key, value in {
                        "user_id": user_id,
                        "actor_user_id": actor.user_id,
                        "kind": kind,
                        "days": days,
                        "reason": reason,
                    }.items()
                ):
                    raise ConflictError(copy_text("shinobipass.retry_conflict"))
                return await membership_status(conn, user_id)
            now = utcnow()
            before = await membership_status(conn, user_id, now=now)
            expiry = max(now, before.expires_at or now) + timedelta(days=days) if kind == "grant" else now
            if before.expires_at is None:
                await conn.execute(sa.insert(db.ShinobipassMembership).values(user_id=user_id, expires_at=expiry))
            else:
                await conn.execute(
                    sa.update(db.ShinobipassMembership)
                    .where(db.ShinobipassMembership.user_id == user_id)
                    .values(expires_at=expiry)
                )
            await conn.execute(
                sa.insert(db.ShinobipassAction).values(
                    user_id=user_id,
                    actor_user_id=actor.user_id,
                    kind=kind,
                    days=days,
                    reason=reason,
                    operation_key=operation_key,
                    expires_at=expiry,
                )
            )
            status = await membership_status(conn, user_id, now=now)
            if kind == "grant":
                await enqueue_expiration(conn, user_id, expiry)
                if status.source == "membership":
                    await enqueue_event(conn, user_id, PASS_GRANTED, {"expires_at": expiry.isoformat()})
            elif before.active and not status.active:
                await enqueue_event(conn, user_id, PASS_REVOKED, {"expires_at": expiry.isoformat()})
            return status
