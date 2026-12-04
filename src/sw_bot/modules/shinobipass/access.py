"""Evaluate all subscription benefits against current roles and expiry."""

from datetime import datetime, timezone

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.database import models as db
from sw_bot.messages import text as copy_text
from sw_bot.modules.shinobipass.contracts import MembershipStatus
from sw_bot.shared.errors.common import EntityNotFoundById


def utcnow():
    """Use one aware clock value per authorization decision."""
    return datetime.now(timezone.utc)


def aware(value):
    """Normalize adapters that return UTC timestamps without timezone information."""
    return value.replace(tzinfo=timezone.utc) if value is not None and value.tzinfo is None else value


def active_membership(user_id, now=None):
    """Build a correlated predicate without changing the caller's authorization joins."""
    now = now or utcnow()
    users = db.TelegramUser.__table__.alias()
    admins = db.VillageAdmin.__table__.alias()
    terms = db.ShinobipassMembership.__table__.alias()
    admin = sa.exists(sa.select(1).where(admins.c.user_id == users.c.user_id)).correlate(users)
    term = sa.exists(sa.select(1).where(terms.c.user_id == users.c.user_id, terms.c.expires_at > now)).correlate(users)
    return sa.exists(
        sa.select(1)
        .select_from(users)
        .where(users.c.user_id == user_id, users.c.is_blocked.is_(False), sa.or_(users.c.is_superadmin, admin, term))
    ).correlate_except(users)


async def membership_status(connection, user_id, *, now=None):
    """Return current access even when the target account is blocked."""
    now = now or utcnow()
    user = (
        (await connection.execute(sa.select(db.TelegramUser.__table__).where(db.TelegramUser.user_id == user_id)))
        .mappings()
        .one_or_none()
    )
    if user is None:
        raise EntityNotFoundById(user_id, "user")
    expiry = (
        await connection.execute(
            sa.select(db.ShinobipassMembership.expires_at).where(db.ShinobipassMembership.user_id == user_id)
        )
    ).scalar_one_or_none()
    expiry = aware(expiry)
    administrator = (
        user["is_superadmin"]
        or (
            await connection.execute(
                sa.select(db.VillageAdmin.user_id).where(db.VillageAdmin.user_id == user_id).limit(1)
            )
        ).first()
        is not None
    )
    active = not user["is_blocked"] and (administrator or expiry is not None and expiry > now)
    source = "administrator" if active and administrator else "membership" if active else "none"
    return MembershipStatus(user_id, bool(active), source, expiry)


async def require_membership(connection, user_id):
    """Gate paid writes without granting access to their underlying resource."""
    status = await membership_status(connection, user_id)
    if not status.active:
        raise ApplicationValidationError(copy_text("shinobipass.required"))
    return status
