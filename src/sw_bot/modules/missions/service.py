"""Mission commands with locked capacity, explicit scope and durable notifications."""

from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.sql.functions import count

from sw_bot.application.character_access import require_character_access, visible_character
from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.application.operations import OperationFactory
from sw_bot.application.policies import require_owner, require_village_admin
from sw_bot.database import models as db
from sw_bot.messages import text as copy_text
from sw_bot.modules.missions import contracts
from sw_bot.modules.missions.access import (
    current_character,
    eligible_character,
    load_mission,
    participant_rows,
    require_available,
    require_visibility,
)
from sw_bot.modules.missions.contracts import MissionDTO
from sw_bot.modules.missions.storage import assign, enqueue, snapshot, store_request
from sw_bot.modules.workflow.contracts import normalize_post_url
from sw_bot.modules.workflow.queries import find_submission_retry, load_request_view
from sw_bot.modules.workflow.storage import add, notify_reviewers, one, utcnow
from sw_bot.shared.errors.common import AccessDeniedError


async def _view(connection, actor, mission):
    """Build a mission card after checking visibility and projecting available actions."""
    own = await require_visibility(connection, actor, mission)
    village = await one(connection, db.Village, db.Village.village_id == mission["village_id"])
    pending = (
        await connection.execute(
            sa.select(count())
            .select_from(db.Request)
            .join(db.MissionRequestDetail, db.MissionRequestDetail.request_id == db.Request.request_id)
            .where(
                db.MissionRequestDetail.mission_id == mission["mission_id"],
                db.MissionRequestDetail.operation == "join",
                db.Request.status == "pending",
            )
        )
    ).scalar_one()
    participants = await participant_rows(connection, mission["mission_id"])
    private_ids = set(
        (await connection.execute(sa.select(db.Character.character_id).where(visible_character(actor)))).scalars()
    )
    participants = [
        row if row["character_id"] in private_ids else {"character_id": row["character_id"], "name": row["name"]}
        for row in participants
    ]
    pending_join = None
    if own and mission["status"] == "planned":
        pending_join = await _pending(
            connection, actor, mission["mission_id"], "join", character_id=own["character_id"]
        )
    return MissionDTO(
        mission["mission_id"],
        {
            **mission,
            "village_name": village["name"] if village else "Все деревни",
            "pending_applications": pending,
            "my_pending_join_request_id": pending_join["request_id"] if pending_join else None,
        },
        tuple(participants),
        actor.is_superadmin or mission["village_id"] in actor.admin_village_ids,
        own["character_id"] if own else None,
    )


async def _pending(connection, actor, mission_id, operation, *, character_id):
    """Reuse only a pending submission that includes this character's identity."""
    return (
        (
            await connection.execute(
                sa.select(db.Request.__table__)
                .join(db.MissionRequestDetail, db.MissionRequestDetail.request_id == db.Request.request_id)
                .where(
                    db.Request.submitter_user_id == actor.user_id,
                    db.Request.status == "pending",
                    db.MissionRequestDetail.mission_id == mission_id,
                    db.MissionRequestDetail.operation == operation,
                    sa.exists(
                        sa.select(1).where(
                            db.MissionRequestParticipant.request_id == db.Request.request_id,
                            db.MissionRequestParticipant.character_id == character_id,
                        )
                    ),
                )
                .order_by(db.Request.request_id)
                .limit(1)
            )
        )
        .mappings()
        .one_or_none()
    )


async def _notification_audience(connection, actor, notification_village_ids):
    """Authorize each requested village and return its deduplicated ID."""
    audience = set(notification_village_ids or ())
    for target_village_id in audience:
        require_village_admin(actor, target_village_id)
    if audience:
        villages = (
            await connection.execute(sa.select(db.Village.village_id).where(db.Village.village_id.in_(audience)))
        ).scalars()
        if set(villages) != audience:
            raise ApplicationValidationError("Выберите деревни для уведомления из списка.")
    return audience


class MissionService:
    """Use existing mission records, request reviews and notification outbox."""

    def __init__(self, operations: OperationFactory):
        """Bind mission operations to authenticated database transactions."""
        self._operations = operations

    # Mission commands retain explicit typed keyword input contracts.
    # pylint: disable-next=too-many-arguments
    async def create_mission(
        self,
        *,
        telegram_id: int,
        village_id: int | None,
        title: str,
        description: str,
        mission_rank: str,
        max_participants: int,
        mission_kind: str = "ordinary",
        submission_key: str | None = None,
        notification_village_ids: list[int] | None = None,
    ) -> MissionDTO:
        """Validate mission details and create an unpublished mission in the authorized scope."""
        title = contracts.text(title, "Название", limit=256)
        description = contracts.text(description, "Описание", optional=True)
        max_participants = contracts.capacity(max_participants)
        if mission_rank not in db.Mission.mission_rank.type.enums or mission_kind not in contracts.KINDS:
            raise ApplicationValidationError(copy_text("missions.service.MissionService.create_mission.text_01"))
        key = contracts.text(submission_key or str(uuid4()), "Ключ создания", limit=96)
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            connection, actor = operation.connection, operation.actor
            require_village_admin(actor, village_id)
            if village_id is not None and not await one(connection, db.Village, db.Village.village_id == village_id):
                raise ApplicationValidationError(copy_text("missions.service.MissionService.create_mission.text_02"))
            existing = await one(
                connection, db.Mission, db.Mission.created_by_user_id == actor.user_id, db.Mission.creation_key == key
            )
            if existing:
                if existing["deleted_at"] is not None:
                    raise ConflictError("Миссия с этим ключом создания удалена.")
                return await _view(connection, actor, existing)
            audience = await _notification_audience(connection, actor, notification_village_ids)
            mission_id = await add(
                connection,
                db.Mission,
                village_id=village_id,
                title=title,
                description=description,
                mission_rank=mission_rank,
                mission_kind=mission_kind,
                max_participants=max_participants,
                created_by_user_id=actor.user_id,
                creation_key=key,
            )
            mission = await load_mission(connection, mission_id)
            if audience:
                users = await connection.execute(
                    sa.select(db.Character.user_id).where(
                        db.Character.status == "active", db.Character.village_id.in_(audience)
                    )
                )
                await enqueue(
                    connection,
                    mission,
                    "mission_created",
                    users.scalars(),
                    copy_text("missions.created_notice", title=title, rank=mission_rank),
                    link=False,
                )
            return await _view(connection, actor, mission)

    async def set_village_statistics(
        self,
        *,
        telegram_id: int,
        village_id: int,
        mission_rank: str,
        previous: tuple[int, int],
        counts: tuple[int, int],
    ):
        """Correct one rank without overwriting outcomes recorded after the editor loaded."""
        if mission_rank not in db.Mission.mission_rank.type.enums or any(
            not isinstance(value, int) or isinstance(value, bool) or not 0 <= value < 2**31
            for value in (*previous, *counts)
        ):
            raise ApplicationValidationError("Проверьте ранг и количество миссий.")
        async with self._operations.by_telegram_id(telegram_id) as operation:
            require_village_admin(operation.actor, village_id)
            connection = operation.connection
            if not await one(connection, db.Village, db.Village.village_id == village_id):
                raise ApplicationValidationError(copy_text("missions.service.MissionService.create_mission.text_02"))
            model = db.VillageMissionStatistic
            expected = sa.and_(model.success_count == previous[0], model.failure_count == previous[1])
            values = {"success_count": counts[0], "failure_count": counts[1], "updated_at": utcnow()}
            if previous == (0, 0):
                command = (
                    insert(model)
                    .values(village_id=village_id, mission_rank=mission_rank, **values)
                    .on_conflict_do_update(
                        index_elements=[model.village_id, model.mission_rank], set_=values, where=expected
                    )
                )
            else:
                command = (
                    sa.update(model)
                    .where(model.village_id == village_id, model.mission_rank == mission_rank, expected)
                    .values(**values)
                )
            changed = (await connection.execute(command.returning(model.mission_rank))).scalar_one_or_none()
            if changed is None:
                raise ConflictError("Счётчик изменился. Обновите данные перед сохранением.")

    async def get_mission(self, *, telegram_id: int, mission_id: int) -> MissionDTO:
        """Return the mission card visible to the authenticated actor."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            return await _view(
                operation.connection, operation.actor, await load_mission(operation.connection, mission_id)
            )

    async def list_missions(
        self, *, telegram_id: int, view: str = "current", offset: int = 0, limit: int = 10
    ) -> tuple[MissionDTO, ...]:
        """Read a bounded mission list filtered for the player's or administrator's selected view."""
        if view not in {"current", "mine", "free", "admin"}:
            raise ApplicationValidationError(copy_text("missions.service.MissionService.list_missions.text_01"))
        async with self._operations.by_telegram_id(telegram_id) as operation:
            connection, actor = operation.connection, operation.actor
            query = sa.select(db.Mission.__table__).where(db.Mission.deleted_at.is_(None))
            own = await current_character(connection, actor)
            membership = sa.exists(
                sa.select(1)
                .select_from(db.MissionParticipant)
                .join(db.Character, db.Character.character_id == db.MissionParticipant.character_id)
                .where(db.MissionParticipant.mission_id == db.Mission.mission_id, db.Character.user_id == actor.user_id)
            )
            open_mission = (
                sa.and_(
                    db.Mission.is_free.is_(True),
                    db.Mission.published_at.is_not(None),
                    db.Mission.status == "planned",
                    sa.or_(db.Mission.publication_audience == "all", db.Mission.village_id == own["village_id"]),
                )
                if own
                else sa.false()
            )
            if view == "admin":
                if not actor.is_superadmin and not actor.admin_village_ids:
                    raise AccessDeniedError(actor.user_id, "missions")
                if not actor.is_superadmin:
                    query = query.where(db.Mission.village_id.in_(actor.admin_village_ids))
            elif view == "mine":
                query = query.where(membership)
            elif view == "current":
                query = query.where(db.Mission.status.in_(("planned", "in_progress")), sa.or_(membership, open_mission))
            else:
                query = query.where(open_mission)
            rows = (
                (
                    await connection.execute(
                        query.order_by(db.Mission.mission_id.desc())
                        .offset(max(0, offset))
                        .limit(min(20, max(1, limit)))
                    )
                )
                .mappings()
                .all()
            )
            result = [await _view(connection, actor, dict(row)) for row in rows]
            return tuple(result)

    async def delete_mission(self, *, telegram_id: int, mission_id: int, revision: int) -> None:
        """Remove a mission from active views and preserve historical references."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            connection, actor = operation.connection, operation.actor
            mission = await load_mission(connection, mission_id, lock=True, include_deleted=True)
            require_village_admin(actor, mission["village_id"])
            if mission["deleted_at"] is not None:
                return
            if mission["revision"] != revision:
                raise ConflictError("Миссия изменилась. Обновите карточку.")
            if mission["status"] == "in_progress":
                raise ConflictError("Сначала отмените или завершите текущую миссию.")
            pending = (
                await connection.execute(
                    sa.select(
                        sa.exists().where(
                            db.MissionRequestDetail.mission_id == mission_id,
                            db.MissionRequestDetail.request_id == db.Request.request_id,
                            db.Request.status == "pending",
                        )
                    )
                )
            ).scalar_one()
            if pending:
                raise ConflictError("Сначала обработайте открытые заявки по миссии.")
            await connection.execute(
                sa.update(db.Mission)
                .where(db.Mission.mission_id == mission_id)
                .values(deleted_at=utcnow(), revision=db.Mission.revision + 1)
            )

    async def edit_mission(self, *, telegram_id: int, mission_id: int, revision: int, fields: dict) -> None:
        """Edit the briefing of a planned mission under the same lock as its participants."""
        title = contracts.text(fields["title"], "Название", limit=256)
        description = contracts.text(fields["description"], "Описание", optional=True)
        rank = fields["mission_rank"]
        capacity = contracts.capacity(fields["max_participants"])
        if rank not in db.Mission.mission_rank.type.enums:
            raise ApplicationValidationError("Выберите ранг миссии.")
        async with self._operations.by_telegram_id(telegram_id) as operation:
            connection, actor = operation.connection, operation.actor
            mission = await load_mission(connection, mission_id, lock=True)
            require_village_admin(actor, mission["village_id"])
            if mission["revision"] != revision or mission["status"] != "planned":
                raise ConflictError("Миссия изменилась. Обновите карточку.")
            assigned = (
                await connection.execute(
                    sa.select(count())
                    .select_from(db.MissionParticipant)
                    .where(db.MissionParticipant.mission_id == mission_id)
                )
            ).scalar_one()
            if assigned > capacity:
                raise ApplicationValidationError("Лимит не может быть меньше числа назначенных участников.")
            await connection.execute(
                sa.update(db.Mission)
                .where(db.Mission.mission_id == mission_id)
                .values(
                    title=title,
                    description=description,
                    mission_rank=rank,
                    max_participants=capacity,
                    revision=db.Mission.revision + 1,
                )
            )

    async def list_assignment_candidates(
        self, *, telegram_id: int, mission_id: int, search: str = "", offset: int = 0
    ) -> tuple[dict, ...]:
        """List active characters eligible to be assigned to a planned mission."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            mission = await load_mission(operation.connection, mission_id)
            require_village_admin(operation.actor, mission["village_id"])
            query = (
                sa.select(db.Character.character_id, db.Character.name)
                .join(db.TelegramUser, db.TelegramUser.user_id == db.Character.user_id)
                .where(
                    db.Character.status == "active",
                    db.TelegramUser.is_blocked.is_(False),
                    ~sa.exists(
                        sa.select(1).where(
                            db.MissionParticipant.mission_id == mission_id,
                            db.MissionParticipant.character_id == db.Character.character_id,
                        )
                    ),
                )
            )
            if not operation.actor.is_superadmin:
                query = query.where(visible_character(operation.actor))
            if search:
                query = query.where(db.Character.name.ilike(f"%{search[:128]}%"))
            rows = (
                (
                    await operation.connection.execute(
                        query.order_by(db.Character.name, db.Character.character_id).offset(max(0, offset)).limit(10)
                    )
                )
                .mappings()
                .all()
            )
            return tuple(dict(row) for row in rows)

    async def assign_participant(
        self, *, telegram_id: int, mission_id: int, character_id: int, expected_revision: int | None = None
    ) -> MissionDTO:
        """Add an eligible participant while the mission is planned and has a free slot."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            connection, actor = operation.connection, operation.actor
            mission = await load_mission(connection, mission_id, lock=True)
            require_village_admin(actor, mission["village_id"])
            require_available(mission, expected_revision=expected_revision)
            character = await eligible_character(connection, character_id)
            await require_character_access(connection, actor, character, admin=True)
            await assign(connection, mission, character_id)
            return await _view(connection, actor, await load_mission(connection, mission_id))

    async def remove_participant(
        self, *, telegram_id: int, mission_id: int, character_id: int, expected_revision: int | None = None
    ) -> MissionDTO:
        """Remove an assigned member before launch, including unavailable characters."""
        return await self._change_participant(telegram_id, mission_id, character_id, None, expected_revision)

    # pylint: disable-next=too-many-arguments
    async def replace_participant(
        self,
        *,
        telegram_id: int,
        mission_id: int,
        character_id: int,
        replacement_character_id: int,
        expected_revision: int | None = None,
    ) -> MissionDTO:
        """Swap one occupied place atomically without temporarily exceeding capacity."""
        return await self._change_participant(
            telegram_id, mission_id, character_id, replacement_character_id, expected_revision
        )

    # The mission lock serializes roster changes with assignment, review and launch.
    # pylint: disable-next=too-many-arguments,too-many-positional-arguments,too-many-locals
    async def _change_participant(self, telegram_id, mission_id, character_id, replacement_id, revision):
        """Remove or replace a planned participant under the mission lock."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            connection, actor = operation.connection, operation.actor
            mission = await load_mission(connection, mission_id, lock=True)
            require_village_admin(actor, mission["village_id"])
            require_available(mission, expected_revision=revision)
            members = await participant_rows(connection, mission_id)
            previous = next((row for row in members if row["character_id"] == character_id), None)
            if previous is None:
                raise ConflictError(copy_text("missions.service.MissionService._change_participant.text_01"))
            await require_character_access(connection, actor, previous, admin=True)
            replacement = None
            if replacement_id is not None:
                if any(row["character_id"] == replacement_id for row in members):
                    raise ConflictError(copy_text("missions.service.MissionService._change_participant.text_02"))
                replacement = await eligible_character(connection, replacement_id, lock=True)
                await require_character_access(connection, actor, replacement, admin=True)
            await connection.execute(
                sa.delete(db.MissionParticipant).where(
                    db.MissionParticipant.mission_id == mission_id, db.MissionParticipant.character_id == character_id
                )
            )
            if replacement is not None:
                await add(connection, db.MissionParticipant, mission_id=mission_id, character_id=replacement_id)
            await connection.execute(
                sa.update(db.Mission)
                .where(db.Mission.mission_id == mission_id)
                .values(revision=db.Mission.revision + 1)
            )
            event = f"mission_roster_{mission['revision'] + 1}"
            await enqueue(
                connection,
                mission,
                event,
                [previous["user_id"]],
                copy_text("missions.service.MissionService._change_participant.text_03", title=mission["title"]),
            )
            if replacement is not None:
                await enqueue(
                    connection,
                    mission,
                    event,
                    [replacement["user_id"]],
                    copy_text("missions.service.MissionService._change_participant.text_04", title=mission["title"]),
                )
            return await _view(connection, actor, await load_mission(connection, mission_id))

    async def publish_mission(
        self, *, telegram_id: int, mission_id: int, audience: str, expected_revision: int | None = None
    ) -> MissionDTO:
        """Publish an open mission to its selected audience and queue one notification per recipient."""
        if audience not in {"all", "village"}:
            raise ApplicationValidationError(copy_text("missions.service.MissionService.publish_mission.text_01"))
        async with self._operations.by_telegram_id(telegram_id) as operation:
            connection, actor = operation.connection, operation.actor
            mission = await load_mission(connection, mission_id, lock=True)
            require_village_admin(actor, mission["village_id"])
            if audience == "village" and mission["village_id"] is None:
                raise ApplicationValidationError(copy_text("missions.service.MissionService.publish_mission.text_02"))
            if audience == "all" and not actor.is_superadmin:
                raise AccessDeniedError(mission_id, "global_mission_publication")
            if mission["published_at"]:
                if mission["publication_audience"] != audience:
                    raise ConflictError(copy_text("missions.service.MissionService.publish_mission.text_03"))
                return await _view(connection, actor, mission)
            require_available(mission, expected_revision=expected_revision)
            await connection.execute(
                sa.update(db.Mission)
                .where(db.Mission.mission_id == mission_id)
                .values(
                    is_free=True, publication_audience=audience, published_at=utcnow(), revision=db.Mission.revision + 1
                )
            )
            recipients = sa.select(db.Character.user_id).where(db.Character.status == "active")
            if audience == "village":
                recipients = recipients.where(db.Character.village_id == mission["village_id"])
            await enqueue(
                connection,
                mission,
                "mission_published",
                (await connection.execute(recipients)).scalars().all(),
                copy_text(
                    "missions.service.MissionService.publish_mission.text_04",
                    title=mission["title"],
                    mission_rank=mission["mission_rank"],
                    max_participants=mission["max_participants"],
                ),
            )
            return await _view(connection, actor, await load_mission(connection, mission_id))

    # Keep the locked request and membership checks within one transaction.
    # pylint: disable-next=too-many-arguments,too-many-locals
    async def request_participation(
        self,
        *,
        telegram_id: int,
        mission_id: int,
        character_id: int,
        submission_key: str | None = None,
        recipient_user_ids: list[int] | None = None,
    ):
        """Create or recover a request to join an open mission for the current character."""
        key = submission_key or str(uuid4())
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            connection, actor = operation.connection, operation.actor
            retry = await find_submission_retry(connection, actor, key, "mission")
            if retry:
                return retry
            mission = await load_mission(connection, mission_id, lock=True)
            await require_visibility(connection, actor, mission)
            require_available(mission)
            character = await eligible_character(connection, character_id)
            require_owner(actor, character["user_id"], entity="character", entity_id=character_id)
            if not mission["is_free"] or not mission["published_at"]:
                raise ConflictError(copy_text("missions.service.MissionService.request_participation.text_01"))
            if mission["publication_audience"] != "all" and character["village_id"] != mission["village_id"]:
                raise AccessDeniedError(mission_id, "mission_join")
            participants = await participant_rows(connection, mission_id)
            if any(row["character_id"] == character_id for row in participants):
                raise ConflictError(copy_text("missions.service.MissionService.request_participation.text_02"))
            if len(participants) >= mission["max_participants"]:
                raise ConflictError(copy_text("missions.approval._validate_join.text_06"))
            pending = await _pending(connection, actor, mission_id, "join", character_id=character_id)
            if pending:
                return await load_request_view(connection, dict(pending), viewer=actor)
            value = snapshot(
                mission,
                operation="join",
                participants=[
                    {"character_id": character_id, "role": None, "result": "unknown", "reward_ryo": 0, "notes": None}
                ],
            )
            request_id = await store_request(connection, actor, mission, value, key)
            await notify_reviewers(connection, request_id, character["village_id"], recipient_user_ids)
            return await load_request_view(
                connection, await one(connection, db.Request, db.Request.request_id == request_id), viewer=actor
            )

    async def start_mission(
        self, *, telegram_id: int, mission_id: int, expected_revision: int | None = None
    ) -> MissionDTO:
        """Start a planned mission that already has assigned participants."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            connection, actor = operation.connection, operation.actor
            mission = await load_mission(connection, mission_id, lock=True)
            require_village_admin(actor, mission["village_id"])
            if mission["status"] == "in_progress":
                return await _view(connection, actor, mission)
            require_available(mission, expected_revision=expected_revision)
            participants = await participant_rows(connection, mission_id)
            if not participants:
                raise ConflictError(copy_text("missions.service.MissionService.start_mission.text_01"))
            for participant in participants:
                character = await eligible_character(connection, participant["character_id"])
                require_village_admin(actor, character["village_id"])
            await connection.execute(
                sa.update(db.Mission)
                .where(db.Mission.mission_id == mission_id)
                .values(status="in_progress", started_at=utcnow(), revision=db.Mission.revision + 1)
            )
            await enqueue(
                connection,
                mission,
                "mission_started",
                [row["user_id"] for row in participants],
                copy_text("missions.service.MissionService.start_mission.text_02", title=mission["title"]),
            )
            return await _view(connection, actor, await load_mission(connection, mission_id))

    # The full submitted report is validated and persisted on this transaction.
    # pylint: disable-next=too-many-arguments,too-many-locals
    async def submit_completion(
        self,
        *,
        telegram_id: int,
        mission_id: int,
        character_id: int,
        result: str,
        report: str,
        post_url: str | None = None,
        submission_key: str | None = None,
        recipient_user_ids: list[int] | None = None,
    ):
        """Create a review request containing the mission outcome and participant rewards."""
        result = contracts.result(result)
        report = contracts.text(report, "Отчёт")
        url = normalize_post_url(post_url) if post_url else None
        key = submission_key or str(uuid4())
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            connection, actor = operation.connection, operation.actor
            retry = await find_submission_retry(connection, actor, key, "mission")
            if retry:
                return retry
            mission = await load_mission(connection, mission_id, lock=True)
            character = await eligible_character(connection, character_id)
            require_owner(actor, character["user_id"], entity="character", entity_id=character_id)
            participants = await participant_rows(connection, mission_id)
            if not any(row["character_id"] == character_id for row in participants):
                raise AccessDeniedError(mission_id, "mission_report")
            if mission["status"] != "in_progress":
                raise ConflictError(copy_text("missions.service.MissionService.submit_completion.text_01"))
            pending = await _pending(connection, actor, mission_id, "complete", character_id=character_id)
            if pending:
                return await load_request_view(connection, dict(pending), viewer=actor)
            proposed = [
                {
                    "character_id": row["character_id"],
                    "role": row["role"],
                    "result": result if row["character_id"] == character_id and result != "mixed" else "unknown",
                    "reward_ryo": 0,
                    "notes": None,
                }
                for row in participants
            ]
            value = snapshot(mission, operation="complete", participants=proposed, report=report)
            value.update(result=result, external_url=url)
            request_id = await store_request(connection, actor, mission, value, key)
            await notify_reviewers(connection, request_id, character["village_id"], recipient_user_ids)
            return await load_request_view(
                connection, await one(connection, db.Request, db.Request.request_id == request_id), viewer=actor
            )

    async def cancel_mission(
        self, *, telegram_id: int, mission_id: int, reason: str, expected_revision: int | None = None
    ) -> MissionDTO:
        """Cancel the mission with a recorded reason and notify affected characters."""
        reason = contracts.text(reason, "Причина отмены")
        async with self._operations.by_telegram_id(telegram_id) as operation:
            connection, actor = operation.connection, operation.actor
            mission = await load_mission(connection, mission_id, lock=True)
            require_village_admin(actor, mission["village_id"])
            if mission["status"] == "cancelled":
                return await _view(connection, actor, mission)
            if mission["status"] not in {"planned", "in_progress"}:
                raise ConflictError(copy_text("missions.service.MissionService.cancel_mission.text_01"))
            if expected_revision is not None and mission["revision"] != expected_revision:
                raise ConflictError(copy_text("missions.access.require_available.text_02"))
            participants = await participant_rows(connection, mission_id)
            await connection.execute(
                sa.update(db.Mission)
                .where(db.Mission.mission_id == mission_id)
                .values(
                    status="cancelled",
                    completed_at=utcnow(),
                    cancellation_reason=reason,
                    revision=db.Mission.revision + 1,
                )
            )
            await enqueue(
                connection,
                mission,
                "mission_cancelled",
                [row["user_id"] for row in participants],
                copy_text(
                    "missions.service.MissionService.cancel_mission.text_03", title=mission["title"], reason=reason
                ),
            )
            return await _view(connection, actor, await load_mission(connection, mission_id))
