"""Request payload projection, current-scope reads and idempotent retry lookup."""

from copy import deepcopy
from datetime import datetime
from typing import Literal

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.sql.functions import count

from sw_bot.application.character_access import protected_owner, visible_character
from sw_bot.application.errors import ApplicationValidationError, ConflictError, RequestNotFoundError
from sw_bot.application.identity import Actor
from sw_bot.application.operations import OperationFactory
from sw_bot.database.models import (
    ApprovedDossier,
    Character,
    CharacterPost,
    CharacterProfileRequestDetail,
    CharacterRegistrationRequestDetail,
    DossierImport,
    DossierImportSource,
    DossierSource,
    MissionRequestDetail,
    MissionRequestParticipant,
    PostRequestDetail,
    Request,
    RequestPayload,
    TelegramUser,
    Village,
    WorkflowDraft,
)
from sw_bot.messages import text as copy_text
from sw_bot.modules.missions.access import review_scope_exclusion
from sw_bot.modules.shinobipass.access import active_membership, require_membership
from sw_bot.modules.workflow.access import WorkflowRow, load_character_context, load_request_context
from sw_bot.modules.workflow.contracts import RequestDTO
from sw_bot.modules.workflow.storage import one
from sw_bot.shared.errors.common import AccessDeniedError, EntityNotFoundById

ReviewQueueSort = Literal["newest", "oldest", "priority", "decided"]


def _effect_collections(payload: WorkflowRow):
    """Locate character outcomes in review envelopes and immutable mission snapshots."""
    if "effects" in payload or "participants" in payload:
        yield payload
    if isinstance(payload.get("snapshot"), dict):
        yield from _effect_collections(payload["snapshot"])


async def project_effect_payload(connection: AsyncConnection, viewer: Actor, payload: WorkflowRow) -> WorkflowRow:
    """Copy a payload and remove targets outside the viewer's current ownership or village scope."""
    projected = deepcopy(payload)
    if viewer.is_superadmin:
        return projected
    collections = tuple(_effect_collections(projected))
    ids = {
        target["character_id"]
        for item in collections
        for field in ("effects", "participants")
        for target in item.get(field, [])
    }
    if not ids:
        return projected
    targets = (
        await connection.execute(
            sa.select(Character.character_id, Character.user_id, Character.village_id).where(
                Character.character_id.in_(ids), visible_character(viewer)
            )
        )
    ).mappings()
    allowed = {
        target["character_id"]
        for target in targets
        if target["user_id"] == viewer.user_id or target["village_id"] in viewer.admin_village_ids
    }
    for item in collections:
        for field in ("effects", "participants"):
            if field in item:
                item[field] = [target for target in item[field] if target["character_id"] in allowed]
    return projected


async def load_request_payload(connection: AsyncConnection, row: WorkflowRow) -> WorkflowRow:
    """Load the immutable submitted material on the caller-owned transaction."""
    imported = await one(connection, DossierImport, DossierImport.request_id == row["request_id"])
    if imported is not None:
        return imported["snapshot"]
    if row["request_type"] == "character_registration":
        detail = await one(
            connection,
            CharacterRegistrationRequestDetail,
            CharacterRegistrationRequestDetail.request_id == row["request_id"],
        )
        if detail is None:
            raise ApplicationValidationError(copy_text("workflow.queries.load_request_payload.text_01"))
        return {key: deepcopy(value) for key, value in detail.items() if key != "request_id"}
    if row["request_type"] == "mission":
        detail = await one(connection, MissionRequestDetail, MissionRequestDetail.request_id == row["request_id"])
        if detail is None:
            raise ApplicationValidationError(copy_text("missions.access.authorize_review.text_01"))
        participants = (
            (
                await connection.execute(
                    sa.select(MissionRequestParticipant.__table__)
                    .where(MissionRequestParticipant.request_id == row["request_id"])
                    .order_by(MissionRequestParticipant.character_id)
                )
            )
            .mappings()
            .all()
        )
        return {
            **{
                key: value.isoformat() if isinstance(value, datetime) else value
                for key, value in detail.items()
                if key != "request_id"
            },
            "participants": [
                {key: value for key, value in participant.items() if key != "request_id"}
                for participant in participants
            ],
            "report": row["submitter_comment"],
        }
    if row["request_type"] == "post":
        detail = await one(connection, PostRequestDetail, PostRequestDetail.request_id == row["request_id"])
        values = {
            key: value.isoformat() if isinstance(value, datetime) else value
            for key, value in detail.items()
            if key != "request_id"
        }
        proposal = await one(connection, RequestPayload, RequestPayload.request_id == row["request_id"])
        if proposal:
            for key in ("effects", "post_purpose", "post_urls"):
                if key in proposal["snapshot"]:
                    values[key] = deepcopy(proposal["snapshot"][key])
        return values
    if row["request_type"] == "character_profile":
        detail = await one(
            connection, CharacterProfileRequestDetail, CharacterProfileRequestDetail.request_id == row["request_id"]
        )
        return {
            key: str(value) if key in {"height_cm", "weight_kg"} and value is not None else value
            for key, value in detail.items()
            if key != "request_id"
        }
    payload = await one(connection, RequestPayload, RequestPayload.request_id == row["request_id"])
    return deepcopy(payload["snapshot"]) if payload else {}


async def load_request_view(
    connection: AsyncConnection, row: WorkflowRow, *, viewer: Actor | None = None
) -> RequestDTO:
    """Build an isolated view, filtering every effect snapshot by current access."""
    submitter = await one(connection, TelegramUser, TelegramUser.user_id == row["submitter_user_id"]) or {}
    display_name = " ".join(
        part.strip() for part in (submitter.get("first_name"), submitter.get("last_name")) if part and part.strip()
    )
    current_village = row.get("current_village_id", row["subject_village_id"])
    current = (
        None
        if row["request_type"] == "character_registration"
        else await one(
            connection,
            Character,
            sa.or_(
                Character.character_id == row["subject_character_id"],
                Character.creation_request_id == row["request_id"],
                Character.registration_request_id == row["request_id"],
            ),
        )
    )
    if current is not None:
        current_village = current["village_id"]
    approved = await one(connection, ApprovedDossier, ApprovedDossier.request_id == row["request_id"])
    result = (
        current["character_id"] if current is not None and current["creation_request_id"] == row["request_id"] else None
    )
    finalized = deepcopy(approved["snapshot"]) if approved else None
    imported = await one(connection, DossierImport, DossierImport.request_id == row["request_id"])
    registration_request_id = imported["registration_request_id"] if imported else None
    if row["request_type"] == "character_registration" or (
        viewer is not None
        and viewer.user_id != row["submitter_user_id"]
        and not (viewer.is_superadmin or viewer.is_questionnaire_reviewer)
    ):
        registration_request_id = None
    payload = deepcopy(await load_request_payload(connection, row))
    if viewer is not None:
        payload = await project_effect_payload(connection, viewer, payload)
        if not viewer.is_superadmin and not any(
            payload.get(field) for field in ("effects", "target_profile", "target_puppets")
        ):
            payload.pop("player_section_changes", None)
        if finalized:
            finalized = await project_effect_payload(connection, viewer, finalized)
    return RequestDTO(
        request_id=row["request_id"],
        request_type=row["request_type"],
        status=row["status"],
        registration_request_id=registration_request_id,
        submitter_user_id=row["submitter_user_id"],
        subject_character_id=row["subject_character_id"],
        subject_village_id=current_village,
        description=row["submitter_comment"],
        payload=payload,
        reviewed_payload=deepcopy(finalized.get("snapshot")) if finalized else None,
        effects=tuple(deepcopy(finalized.get("effects", []))) if finalized else (),
        review_note=row["decision_comment"],
        result_character_id=result,
        created_at=row["submitted_at"],
        submitter_username=submitter.get("username"),
        submitter_display_name=display_name or None,
    )


async def find_submission_retry(
    connection: AsyncConnection, actor: Actor, key: str, request_type: str
) -> RequestDTO | None:
    """Return an authorized retry without trusting the old submission scope."""
    if not isinstance(key, str) or not key.strip() or len(key) > 96:
        raise ApplicationValidationError(copy_text("workflow.queries.find_submission_retry.text_01"))
    row = await one(connection, Request, Request.submitter_user_id == actor.user_id, Request.submission_key == key)
    if row and row["request_type"] != request_type:
        raise ConflictError(copy_text("workflow.queries.find_submission_retry.text_02"))
    if row:
        row = await load_request_context(connection, actor, row["request_id"])
        return await load_request_view(connection, row, viewer=actor)
    return None


async def load_review_draft(
    conn: AsyncConnection, actor: Actor, row: WorkflowRow, *, lock: bool = False
) -> WorkflowRow:
    """Load this reviewer's draft or initialize it from immutable submitted data."""
    draft = await one(
        conn,
        WorkflowDraft,
        WorkflowDraft.owner_user_id == actor.user_id,
        WorkflowDraft.request_id == row["request_id"],
        WorkflowDraft.draft_kind == "review",
        WorkflowDraft.is_closed.is_(False),
        lock=lock,
    )
    if draft is not None:
        return draft
    original = await load_request_payload(conn, row)
    return {
        "revision": 0,
        "payload": {
            "snapshot": original,
            "effects": original.get("effects", []) if row["request_type"] in {"manual_adjustment", "post"} else [],
            "resolutions": {},
        },
    }


def _review_queue_query(
    actor: Actor,
    *,
    status: str | None,
    request_type: str | None = None,
    village_id: int | None = None,
    submitter_user_id: int | None = None,
):
    """Share current-village visibility across pages and totals."""
    if status is not None and status not in Request.status.type.enums:
        raise ApplicationValidationError(copy_text("workflow.queries._review_queue_query.text_01"))
    if request_type is not None and request_type not in Request.request_type.type.enums:
        raise ApplicationValidationError(copy_text("workflow.queries._review_queue_query.text_02"))
    if not (actor.is_superadmin or actor.admin_village_ids or actor.is_questionnaire_reviewer):
        raise AccessDeniedError(actor.user_id, "moderation")
    village = sa.case((Character.character_id.is_not(None), Character.village_id), else_=Request.subject_village_id)
    statement = sa.select(Request.__table__).outerjoin(
        Character,
        sa.or_(
            Character.character_id == Request.subject_character_id,
            Character.creation_request_id == Request.request_id,
        ),
    )
    if status is not None:
        statement = statement.where(Request.status == status)
    if not actor.is_superadmin:
        ordinary = sa.and_(
            Request.request_type != "character_registration",
            village.in_(actor.admin_village_ids),
            ~protected_owner(sa.func.coalesce(Character.user_id, Request.submitter_user_id)),
        )
        ordinary = sa.and_(ordinary, sa.or_(Request.request_type != "mission", ~review_scope_exclusion(actor)))
        questionnaires = sa.and_(
            actor.is_questionnaire_reviewer,
            Request.request_type == "character_registration",
            Request.submitter_user_id != actor.user_id,
        )
        statement = statement.where(sa.or_(ordinary, questionnaires))
    if request_type is not None:
        statement = statement.where(Request.request_type == request_type)
    if village_id is not None:
        statement = statement.where(village == village_id)
    if submitter_user_id is not None:
        statement = statement.where(Request.submitter_user_id == submitter_user_id)
    return statement


class RequestQueries:
    """Read request and post views without changing workflow state."""

    def __init__(self, operations: OperationFactory) -> None:
        """Bind the application transaction factory."""
        self._operations = operations

    async def get_request(self, *, telegram_id: int, request_id: int) -> RequestDTO:
        """Read a request using current character ownership and village access."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            return await load_request_view(
                operation.connection,
                await load_request_context(operation.connection, operation.actor, request_id),
                viewer=operation.actor,
            )

    async def get_my_request(self, *, telegram_id: int, request_id: int) -> tuple[RequestDTO, bool]:
        """Return only a player's own submission, with its current subject ownership."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            conn, actor = operation.connection, operation.actor
            await require_membership(conn, actor.user_id)
            owned = await one(
                conn, Request, Request.request_id == request_id, Request.submitter_user_id == actor.user_id
            )
            if owned is None:
                raise RequestNotFoundError(request_id)
            try:
                row = await load_request_context(conn, actor, request_id)
            except (AccessDeniedError, EntityNotFoundById):
                raise RequestNotFoundError(request_id) from None
            return await load_request_view(conn, row, viewer=actor), row["owner_user_id"] == actor.user_id

    async def list_sources(self, *, telegram_id: int, request_id: int) -> tuple[WorkflowRow, ...]:
        """Return source metadata only after authorizing its linked request."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            await load_request_context(operation.connection, operation.actor, request_id)
            rows = (
                (
                    await operation.connection.execute(
                        sa.select(DossierSource.__table__)
                        .join(DossierImportSource, DossierImportSource.source_id == DossierSource.source_id)
                        .where(DossierImportSource.request_id == request_id)
                        .order_by(DossierSource.source_id)
                    )
                )
                .mappings()
                .all()
            )
            return tuple((dict(row) for row in rows))

    # pylint: disable-next=too-many-arguments
    async def list_my_requests(
        self, *, telegram_id: int, status: str | None = None, limit: int = 20, offset: int = 0, player_workspace=False
    ) -> list[RequestDTO]:
        """List submissions still visible under current subject ownership."""
        if status is not None and status not in Request.status.type.enums:
            raise ApplicationValidationError(copy_text("workflow.queries._review_queue_query.text_01"))
        async with self._operations.by_telegram_id(telegram_id) as operation:
            actor = operation.actor
            if player_workspace:
                await require_membership(operation.connection, actor.user_id)
            statement = (
                sa.select(Request.__table__)
                .outerjoin(
                    Character,
                    sa.or_(
                        Character.character_id == Request.subject_character_id,
                        Character.creation_request_id == Request.request_id,
                    ),
                )
                .where(Request.submitter_user_id == actor.user_id)
            )
            if not actor.is_superadmin:
                statement = statement.where(
                    sa.or_(
                        Character.character_id.is_(None),
                        visible_character(actor),
                    )
                )
            if status is not None:
                statement = statement.where(Request.status == status)
            rows = (
                (
                    await operation.connection.execute(
                        statement.order_by(Request.request_id.desc())
                        .limit(min(max(limit, 1), 50))
                        .offset(max(offset, 0))
                    )
                )
                .mappings()
                .all()
            )
            if player_workspace:
                return [
                    RequestDTO(
                        request_id=row["request_id"],
                        request_type=row["request_type"],
                        status=row["status"],
                        submitter_user_id=row["submitter_user_id"],
                        subject_character_id=row["subject_character_id"],
                        subject_village_id=row["subject_village_id"],
                        description=row["submitter_comment"],
                        review_note=row["decision_comment"],
                        created_at=row["submitted_at"],
                    )
                    for row in rows
                ]
            return [await load_request_view(operation.connection, dict(row), viewer=actor) for row in rows]

    # pylint: disable-next=too-many-arguments
    async def list_review_queue(
        self,
        *,
        telegram_id: int,
        status: str | None = "pending",
        request_type: str | None = None,
        village_id: int | None = None,
        submitter_user_id: int | None = None,
        limit: int = 20,
        offset: int = 0,
        sort: ReviewQueueSort = "priority",
    ) -> list[RequestDTO]:
        """List requests in the reviewer's current village scope."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            actor = operation.actor
            statement = _review_queue_query(
                actor,
                status=status,
                request_type=request_type,
                village_id=village_id,
                submitter_user_id=submitter_user_id,
            )
            order = {
                "newest": (Request.submitted_at.desc(), Request.request_id.desc()),
                "oldest": (Request.submitted_at.asc(), Request.request_id.asc()),
                "decided": (Request.decided_at.desc().nulls_last(), Request.request_id.desc()),
                "priority": (
                    sa.case((active_membership(Request.submitter_user_id), 1), else_=0).desc(),
                    Request.submitted_at.asc(),
                    Request.request_id.asc(),
                ),
            }[sort]
            rows = (
                (
                    await operation.connection.execute(
                        statement.order_by(*order).limit(min(max(limit, 1), 50)).offset(max(offset, 0))
                    )
                )
                .mappings()
                .all()
            )
            return [await load_request_view(operation.connection, dict(row), viewer=actor) for row in rows]

    async def count_review_queue(
        self,
        *,
        telegram_id: int,
        status: str | None = "pending",
        request_type: str | None = None,
        village_id: int | None = None,
        submitter_user_id: int | None = None,
    ) -> int:
        """Count all visible requests without applying a page limit."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            query = _review_queue_query(
                operation.actor,
                status=status,
                request_type=request_type,
                village_id=village_id,
                submitter_user_id=submitter_user_id,
            )
            result = await operation.connection.execute(sa.select(count()).select_from(query.subquery()))
            return result.scalar_one()

    async def list_review_filter_options(
        self,
        *,
        telegram_id: int,
        kind: str,
        status: str | None = "pending",
        limit: int = 10,
        offset: int = 0,
    ) -> list[WorkflowRow]:
        """List bounded filter choices from currently reviewable requests only."""
        if kind not in {"village", "submitter"}:
            raise ApplicationValidationError(
                copy_text("workflow.queries.RequestQueries.list_review_filter_options.text_01")
            )
        async with self._operations.by_telegram_id(telegram_id) as operation:
            query = _review_queue_query(operation.actor, status=status)
            if kind == "submitter":
                visible = query.with_only_columns(Request.submitter_user_id).distinct().subquery()
                statement = (
                    sa.select(TelegramUser.__table__)
                    .join(visible, visible.c.submitter_user_id == TelegramUser.user_id)
                    .order_by(TelegramUser.user_id)
                )
            else:
                village = sa.case(
                    (Character.character_id.is_not(None), Character.village_id), else_=Request.subject_village_id
                )
                visible = query.with_only_columns(village.label("village_id")).distinct().subquery()
                statement = (
                    sa.select(Village.__table__)
                    .join(visible, visible.c.village_id == Village.village_id)
                    .order_by(Village.village_id)
                )
            rows = (
                (await operation.connection.execute(statement.limit(min(max(limit, 1), 50)).offset(max(offset, 0))))
                .mappings()
                .all()
            )
            if kind == "village":
                return [{"id": row["village_id"], "label": row["name"]} for row in rows]
            result = []
            for row in rows:
                name = " ".join(part for part in (row["first_name"], row["last_name"]) if part)
                label = "@" + row["username"] if row["username"] else f"{name or str(row['user_id'])} (без username)"
                result.append({"id": row["user_id"], "label": label})
            return result

    async def list_character_posts(
        self, *, telegram_id: int, character_id: int, limit: int = 20, offset: int = 0
    ) -> list[WorkflowRow]:
        """List accepted posts after checking current character access."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            await load_character_context(operation.connection, operation.actor, character_id)
            rows = (
                (
                    await operation.connection.execute(
                        sa.select(CharacterPost.__table__)
                        .where(CharacterPost.character_id == character_id)
                        .order_by(CharacterPost.post_id.desc())
                        .limit(min(max(limit, 1), 50))
                        .offset(max(offset, 0))
                    )
                )
                .mappings()
                .all()
            )
            return [dict(row) for row in rows]

    async def get_post(self, *, telegram_id: int, post_id: int) -> WorkflowRow:
        """Load an accepted post within the character's current access scope."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            post = await one(operation.connection, CharacterPost, CharacterPost.post_id == post_id)
            if post is None:
                raise ApplicationValidationError(
                    copy_text("workflow.dossier_changes.DossierChangeService.list_post_changes.text_01")
                )
            await load_character_context(operation.connection, operation.actor, post["character_id"])
            return post
