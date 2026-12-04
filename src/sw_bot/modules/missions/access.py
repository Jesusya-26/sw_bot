"""Authorize mission visibility and targets using current character ownership."""

import sqlalchemy as sa

from sw_bot.application.character_access import protected_owner, require_character_access
from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.application.policies import require_village_admin
from sw_bot.database import models as db
from sw_bot.messages import text as copy_text
from sw_bot.modules.economy.effect_handlers.validation import positive_id
from sw_bot.modules.workflow.storage import one
from sw_bot.shared.errors.common import AccessDeniedError


async def load_mission(connection, mission_id, *, lock=False, include_deleted=False):
    """Load a mission by positive identifier and optionally lock it before a transition."""
    row = await one(connection, db.Mission, db.Mission.mission_id == positive_id(mission_id), lock=lock)
    if row is None or (row.get("deleted_at") is not None and not include_deleted):
        raise ApplicationValidationError(copy_text("missions.access.load_mission.text_01"))
    return row


async def current_character(connection, actor):
    """Return the actor's active character, or None if they have none."""
    return await one(connection, db.Character, db.Character.user_id == actor.user_id, db.Character.status == "active")


async def eligible_character(connection, character_id, *, lock=False):
    """Require an active character whose owner still has access to the game."""
    row = await one(connection, db.Character, db.Character.character_id == positive_id(character_id), lock=lock)
    if row is None or row["status"] != "active":
        raise ApplicationValidationError(copy_text("missions.access.eligible_character.text_01"))
    owner = await one(connection, db.TelegramUser, db.TelegramUser.user_id == row["user_id"])
    if not owner or owner["is_blocked"]:
        raise ApplicationValidationError(copy_text("missions.access.eligible_character.text_02"))
    return row


async def require_visibility(connection, actor, mission):
    """Enforce the mission audience and village rules, returning the actor's active character."""
    own = await current_character(connection, actor)
    if actor.is_superadmin or mission["village_id"] in actor.admin_village_ids:
        return own
    membership = (
        await connection.execute(
            sa.select(db.MissionParticipant.character_id)
            .join(db.Character, db.Character.character_id == db.MissionParticipant.character_id)
            .where(db.MissionParticipant.mission_id == mission["mission_id"], db.Character.user_id == actor.user_id)
            .limit(1)
        )
    ).scalar_one_or_none()
    if membership is not None:
        return own
    if own:
        if mission["published_at"] and (
            mission["publication_audience"] == "all" or own["village_id"] == mission["village_id"]
        ):
            return own
    raise AccessDeniedError(mission["mission_id"], "mission")


def require_available(mission, *, expected_revision=None):
    """Require a mission that is still open for planning or participation."""
    if mission["status"] != "planned":
        raise ConflictError(copy_text("missions.access.require_available.text_01"))
    if expected_revision is not None and mission["revision"] != expected_revision:
        raise ConflictError(copy_text("missions.access.require_available.text_02"))


async def participant_rows(connection, mission_id):
    """Return mission participants and the character fields needed by cards and decisions."""
    rows = (
        (
            await connection.execute(
                sa.select(
                    db.MissionParticipant.__table__, db.Character.name, db.Character.user_id, db.Character.village_id
                )
                .join(db.Character, db.Character.character_id == db.MissionParticipant.character_id)
                .where(db.MissionParticipant.mission_id == mission_id)
                .order_by(db.Character.character_id)
            )
        )
        .mappings()
        .all()
    )
    return [dict(row) for row in rows]


async def authorize_review(connection, actor, row):
    """Authorize by mission village and every participant's current village."""
    detail = await one(connection, db.MissionRequestDetail, db.MissionRequestDetail.request_id == row["request_id"])
    if not detail:
        raise ApplicationValidationError(copy_text("missions.access.authorize_review.text_01"))
    mission = await load_mission(connection, detail["mission_id"], include_deleted=True)
    require_village_admin(actor, mission["village_id"])
    participants = (
        (
            await connection.execute(
                sa.select(db.MissionRequestParticipant.character_id)
                .where(db.MissionRequestParticipant.request_id == row["request_id"])
                .order_by(db.MissionRequestParticipant.character_id)
            )
        )
        .scalars()
        .all()
    )
    for character_id in participants:
        character = await one(connection, db.Character, db.Character.character_id == character_id)
        if character is None:
            raise ApplicationValidationError(copy_text("missions.access.authorize_review.text_02"))
        await require_character_access(connection, actor, character, admin=True)


def review_scope_exclusion(actor):
    """Hide mission requests that a village reviewer cannot decide."""
    return sa.exists(
        sa.select(1)
        .select_from(db.MissionRequestParticipant)
        .join(db.Character, db.Character.character_id == db.MissionRequestParticipant.character_id)
        .where(
            db.MissionRequestParticipant.request_id == db.Request.request_id,
            sa.or_(
                protected_owner(db.Character.user_id),
                db.Character.village_id.is_(None),
                db.Character.village_id.not_in(actor.admin_village_ids),
            ),
        )
        .correlate(db.Request)
    )
