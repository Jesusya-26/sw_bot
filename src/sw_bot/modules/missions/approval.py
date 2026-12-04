"""Project and atomically apply reviewed mission participation and completion."""

from copy import deepcopy

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert

from sw_bot.application.character_access import require_character_access
from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.database import models as db
from sw_bot.messages import text as copy_text
from sw_bot.modules.economy.effect_handlers.contracts import EffectContext
from sw_bot.modules.economy.effect_handlers.wallet import WalletHandler
from sw_bot.modules.missions import contracts
from sw_bot.modules.missions.access import (
    authorize_review,
    eligible_character,
    load_mission,
    participant_rows,
    require_available,
)
from sw_bot.modules.missions.storage import assign, enqueue
from sw_bot.modules.workflow.storage import one, utcnow


def normalize_review(original, candidate):
    """Keep submitted identity fixed while allowing explicit results and manual rewards."""
    if not isinstance(candidate, dict) or set(candidate) != set(original):
        raise ApplicationValidationError(copy_text("missions.approval.normalize_review.text_01"))
    allowed = {"result", "total_reward_ryo", "participants"} if original["operation"] == "complete" else set()
    if any(candidate[key] != original[key] for key in original if key not in allowed):
        raise ApplicationValidationError(copy_text("missions.approval.normalize_review.text_02"))
    result = deepcopy(candidate)
    if original["operation"] != "complete":
        return result
    contracts.result(result["result"])
    if not isinstance(result["participants"], list) or len(result["participants"]) != len(original["participants"]):
        raise ApplicationValidationError(copy_text("missions.approval.normalize_review.text_03"))
    for before, after in zip(original["participants"], result["participants"]):
        if (
            not isinstance(after, dict)
            or set(before) != set(after)
            or any(after[key] != before[key] for key in before if key not in {"result", "reward_ryo", "notes"})
        ):
            raise ApplicationValidationError(copy_text("missions.approval.normalize_review.text_04"))
        if after["result"] != "unknown":
            contracts.result(after["result"], individual=True)
        after["reward_ryo"] = contracts.reward(after["reward_ryo"])
        if after.get("notes") is not None:
            after["notes"] = contracts.text(after["notes"], "Примечание", optional=True)
    result["total_reward_ryo"] = sum(row["reward_ryo"] for row in result["participants"])
    return result


async def validate_mission_decision(connection, actor, row, payload):
    """Route a reviewed mission operation after checking all current participant rights."""
    await authorize_review(connection, actor, row)
    value = payload["snapshot"]
    mission = await load_mission(connection, value["mission_id"])
    if payload.get("effects"):
        return ["Награды за миссию укажите в результатах участников."]
    if value["operation"] == "join":
        return await _validate_join(connection, mission, row, value)
    if value["operation"] == "complete":
        return await _validate_completion(connection, actor, mission, value)
    return ["Этот вид изменения миссии не поддерживается."]


async def _validate_join(connection, mission, row, value):
    """Recheck participation eligibility and capacity at the point of approval."""
    try:
        require_available(mission)
        if not mission["published_at"] or not mission["is_free"]:
            raise ConflictError(copy_text("missions.approval._validate_join.text_01"))
        if len(value["participants"]) != 1:
            raise ApplicationValidationError(copy_text("missions.approval._validate_join.text_02"))
        character = await eligible_character(connection, value["participants"][0]["character_id"])
        if character["user_id"] != row["submitter_user_id"]:
            raise ApplicationValidationError(copy_text("missions.approval._validate_join.text_03"))
        if mission["publication_audience"] != "all" and character["village_id"] != mission["village_id"]:
            raise ConflictError(copy_text("missions.approval._validate_join.text_04"))
        members = await participant_rows(connection, mission["mission_id"])
        if any(part["character_id"] == character["character_id"] for part in members):
            raise ConflictError(copy_text("missions.approval._validate_join.text_05"))
        if len(members) >= mission["max_participants"]:
            raise ConflictError(copy_text("missions.approval._validate_join.text_06"))
    except (ApplicationValidationError, ConflictError) as error:
        return [error.public_message]
    return []


async def _validate_completion(connection, actor, mission, value):
    """Require an active mission and a complete result for its actual participants."""
    if mission["status"] != "in_progress":
        return ["Миссия уже завершена, отменена или ещё не началась."]
    if mission["revision"] != value["expected_mission_revision"]:
        return ["Миссия изменилась после отправки отчёта."]
    members = await participant_rows(connection, mission["mission_id"])
    if {part["character_id"] for part in value["participants"]} != {part["character_id"] for part in members}:
        return ["Состав участников миссии изменился."]
    outcomes = []
    context = EffectContext(connection, actor)
    try:
        contracts.result(value["result"])
        for participant in value["participants"]:
            outcomes.append(contracts.result(participant["result"], individual=True))
            amount = contracts.reward(participant["reward_ryo"])
            if amount:
                await WalletHandler().project(
                    context, {"kind": "wallet", "character_id": participant["character_id"], "amount_ryo": amount}
                )
        expected = "mixed" if len(set(outcomes)) > 1 else outcomes[0]
        if expected != value["result"]:
            raise ApplicationValidationError(copy_text("missions.approval._validate_completion.text_01"))
        if value["total_reward_ryo"] != sum(part["reward_ryo"] for part in value["participants"]):
            raise ApplicationValidationError(copy_text("missions.approval._validate_completion.text_02"))
    except (ApplicationValidationError, IndexError) as error:
        return [
            error.public_message if isinstance(error, ApplicationValidationError) else "Назначьте участников миссии."
        ]
    return []


async def _increment_statistics(connection, mission, participant):
    """Increment the character's mission totals for the mission rank and result."""
    model = db.CharacterMissionStatistic
    row = await one(
        connection,
        model,
        model.character_id == participant["character_id"],
        model.mission_rank == mission["mission_rank"],
        lock=True,
    )
    field = "success_count" if participant["result"] == "success" else "failure_count"
    if row is None:
        # Missing historical counters remain unknown; the completed mission itself is recorded.
        await connection.execute(
            sa.insert(model).values(
                character_id=participant["character_id"],
                mission_rank=mission["mission_rank"],
                success_count=None,
                failure_count=None,
            )
        )
    elif row[field] is not None:
        await connection.execute(
            sa.update(model)
            .where(model.character_id == participant["character_id"], model.mission_rank == mission["mission_rank"])
            .values(**{field: getattr(model, field) + 1}, updated_at=utcnow())
        )


async def apply_mission(connection, actor, row, payload):
    """Mission precedes character and wallet locks across every capacity-sensitive command."""
    value = payload["snapshot"]
    mission = await load_mission(connection, value["mission_id"], lock=True)
    issues = await validate_mission_decision(connection, actor, row, payload)
    if issues:
        raise ConflictError("\n".join(issues))
    if value["operation"] == "join":
        await assign(connection, mission, value["participants"][0]["character_id"])
        return
    participants = sorted(value["participants"], key=lambda participant: participant["character_id"])
    for participant in participants:
        character = await one(
            connection, db.Character, db.Character.character_id == participant["character_id"], lock=True
        )
        await require_character_access(connection, actor, character, admin=True)
    context = EffectContext(connection, actor, lock=True)
    for participant in participants:
        await _apply_participant(context, mission, row["request_id"], participant)
    if mission["village_id"] is not None and value["result"] in {"success", "failure"}:
        await _increment_village_statistics(connection, mission, value["result"])
    await connection.execute(
        sa.update(db.Mission)
        .where(db.Mission.mission_id == mission["mission_id"])
        .values(
            status="failed" if value["result"] == "failure" else "completed",
            result=value["result"],
            total_reward_ryo=value["total_reward_ryo"],
            completed_at=utcnow(),
            revision=db.Mission.revision + 1,
            source_request_id=row["request_id"],
        )
    )
    users = (
        (
            await connection.execute(
                sa.select(db.Character.user_id).where(
                    db.Character.character_id.in_([part["character_id"] for part in participants])
                )
            )
        )
        .scalars()
        .all()
    )
    await enqueue(
        connection,
        mission,
        "mission_completed",
        users,
        copy_text(
            "missions.approval.apply_mission.text_01", title=mission["title"], value=contracts.RESULTS[value["result"]]
        ),
    )


async def _apply_participant(context, mission, request_id, participant):
    """Persist one result, its historical counter and the reviewed wallet journal."""
    connection = context.connection
    await connection.execute(
        sa.update(db.MissionParticipant)
        .where(
            db.MissionParticipant.mission_id == mission["mission_id"],
            db.MissionParticipant.character_id == participant["character_id"],
        )
        .values(result=participant["result"], reward_ryo=participant["reward_ryo"], notes=participant.get("notes"))
    )
    await _increment_statistics(connection, mission, participant)
    if participant["reward_ryo"]:
        handler = WalletHandler()
        effect = handler.normalize(
            {"kind": "wallet", "character_id": participant["character_id"], "amount_ryo": participant["reward_ryo"]}
        )
        before, after = await handler.project(context, effect)
        await handler.persist(context, request_id, {"effect": effect, "before": before, "after": after})


async def _increment_village_statistics(connection, mission, result):
    """Record the completed mission result in the issuing village's statistics."""
    model = db.VillageMissionStatistic
    field = "success_count" if result == "success" else "failure_count"
    await connection.execute(
        insert(model)
        .values(village_id=mission["village_id"], mission_rank=mission["mission_rank"], **{field: 1})
        .on_conflict_do_update(
            index_elements=[model.village_id, model.mission_rank],
            set_={field: getattr(model, field) + 1, "updated_at": utcnow()},
        )
    )
