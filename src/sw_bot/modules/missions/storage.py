"""Mission snapshots, notifications and row-locked participant assignment."""

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert

from sw_bot.application.errors import ConflictError
from sw_bot.database import models as db
from sw_bot.messages import text as copy_text
from sw_bot.modules.missions.access import eligible_character, participant_rows, require_available
from sw_bot.modules.workflow.storage import add


async def enqueue(connection, mission, event, user_ids, text, *, link=True):
    """Enqueue once per mission event and destination on the caller's transaction."""
    recipients = (
        (
            await connection.execute(
                sa.select(db.TelegramUser.user_id).where(
                    db.TelegramUser.user_id.in_(set(user_ids)), db.TelegramUser.is_blocked.is_(False)
                )
            )
        )
        .scalars()
        .all()
    )
    for user_id in recipients:
        await connection.execute(
            insert(db.NotificationOutbox)
            .values(
                recipient_user_id=user_id,
                event_type=event,
                payload={"text": text, **({"mission_id": mission["mission_id"]} if link else {})},
                deduplication_key=f"{event}:{mission['mission_id']}:{user_id}",
            )
            .on_conflict_do_nothing(index_elements=[db.NotificationOutbox.deduplication_key])
        )


async def assign(connection, mission, character_id):
    """The caller locks Mission before checking capacity or inserting a member."""
    require_available(mission)
    character = await eligible_character(connection, character_id, lock=True)
    rows = await participant_rows(connection, mission["mission_id"])
    if any(row["character_id"] == character_id for row in rows):
        return False
    if len(rows) >= mission["max_participants"]:
        raise ConflictError(copy_text("missions.approval._validate_join.text_06"))
    await add(connection, db.MissionParticipant, mission_id=mission["mission_id"], character_id=character_id)
    await connection.execute(
        sa.update(db.Mission)
        .where(db.Mission.mission_id == mission["mission_id"])
        .values(revision=db.Mission.revision + 1)
    )
    await enqueue(
        connection,
        mission,
        "mission_assigned",
        [character["user_id"]],
        copy_text("missions.storage.assign.text_02", title=mission["title"]),
    )
    return True


def snapshot(mission, *, operation, participants, report=None):
    """Capture stable mission fields used as evidence for an approval request."""
    fields = (
        "mission_id",
        "village_id",
        "mission_rank",
        "mission_kind",
        "title",
        "description",
        "external_url",
        "status",
        "result",
        "total_reward_ryo",
        "started_at",
        "completed_at",
    )
    values = {
        field: mission[field].isoformat() if isinstance(mission[field], datetime) else mission[field]
        for field in fields
    }
    return {
        **values,
        "operation": operation,
        "expected_mission_revision": mission["revision"],
        "participants": participants,
        "report": report,
    }


async def store_request(connection, actor, mission, value, submission_key):
    """Persist immutable mission details and proposed participant results."""
    request_id = await add(
        connection,
        db.Request,
        request_type="mission",
        submitter_user_id=actor.user_id,
        subject_village_id=mission["village_id"],
        submission_key=submission_key,
        submitter_comment=value.get("report"),
        external_url=value.get("external_url"),
    )
    fields = {key: part for key, part in value.items() if key not in {"participants", "report"}}
    for key in ("started_at", "completed_at"):
        if isinstance(fields.get(key), str):
            fields[key] = datetime.fromisoformat(fields[key])
    await add(connection, db.MissionRequestDetail, request_id=request_id, **fields)
    for participant in value["participants"]:
        await connection.execute(
            sa.insert(db.MissionRequestParticipant).values(
                request_id=request_id,
                **{key: participant.get(key) for key in ("character_id", "role", "result", "reward_ryo", "notes")},
            )
        )
    return request_id
