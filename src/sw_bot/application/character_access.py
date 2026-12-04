"""Current character privacy shared by dossiers, workflow, inventory and attachments."""

import sqlalchemy as sa

from sw_bot.application.policies import require_unblocked, require_village_admin
from sw_bot.database import models as db
from sw_bot.shared.errors.common import AccessDeniedError


def protected_owner(owner_column):
    """Correlate against the account role instead of copying it into game records."""
    return sa.exists(
        sa.select(1)
        .where(db.TelegramUser.user_id == owner_column, db.TelegramUser.is_superadmin.is_(True))
        .correlate_except(db.TelegramUser)
    )


def visible_character(actor):
    """Restrict private projections; roster listings intentionally use a wider scope."""
    if actor.is_superadmin:
        return sa.true()
    return sa.or_(
        db.Character.user_id == actor.user_id,
        sa.and_(db.Character.village_id.in_(actor.admin_village_ids), ~protected_owner(db.Character.user_id)),
    )


async def require_subject_access(connection, actor, *, owner_user_id, village_id, subject):
    """Protect superadmin subjects before any private read or administrative mutation."""
    require_unblocked(actor)
    if actor.is_superadmin or actor.user_id == owner_user_id:
        return
    require_village_admin(actor, village_id)
    protected = (
        await connection.execute(
            sa.select(db.TelegramUser.is_superadmin).where(db.TelegramUser.user_id == owner_user_id)
        )
    ).scalar_one_or_none()
    if protected is not False:
        entity_id, entity = subject
        raise AccessDeniedError(entity_id, entity)


async def require_character_access(connection, actor, character, *, admin=False):
    """Authorize against current ownership and village on the caller's transaction."""
    if admin:
        require_village_admin(actor, character["village_id"])
    await require_subject_access(
        connection,
        actor,
        owner_user_id=character["user_id"],
        village_id=character["village_id"],
        subject=(character["character_id"], "character"),
    )
