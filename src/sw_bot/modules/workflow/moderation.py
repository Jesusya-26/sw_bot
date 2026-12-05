"""Reviewer drafts, validation and atomic decisions with durable notifications."""

from copy import deepcopy
from dataclasses import replace

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.application.identity import Actor
from sw_bot.application.operations import OperationFactory
from sw_bot.database.models import (
    ApprovedDossier,
    Character,
    Request,
    RequestInventoryEffect,
    TelegramUser,
    WorkflowDraft,
)
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.review_retention import retain_resolutions
from sw_bot.modules.catalogs.service import validate_resolutions
from sw_bot.modules.dossiers.approval import import_clan_correction
from sw_bot.modules.economy.effects import normalize_effects
from sw_bot.modules.workflow.access import WorkflowRow, load_character_context, load_request_context
from sw_bot.modules.workflow.apply import apply_decision, inspect_effects, preview_effects, validate_decision
from sw_bot.modules.workflow.contracts import DecisionPreview, DraftDTO, RequestDTO
from sw_bot.modules.workflow.profiles import ADMIN_PROFILE_FIELDS, PLAYER_PROFILE_FIELDS, validate_review_snapshot
from sw_bot.modules.workflow.queries import (
    load_request_payload,
    load_request_view,
    load_review_draft,
    project_effect_payload,
)
from sw_bot.modules.workflow.storage import add, close_reviews, draft_dto, notify, one, utcnow


async def _save_review_payload(
    connection: AsyncConnection, actor: Actor, request: WorkflowRow, draft: WorkflowRow, payload: WorkflowRow
) -> DraftDTO:
    """Persist a previously validated review while the request and draft locks are held."""
    if "draft_id" in draft:
        draft_id = draft["draft_id"]
        await connection.execute(
            sa.update(WorkflowDraft)
            .where(WorkflowDraft.draft_id == draft_id)
            .values(payload=payload, revision=draft["revision"] + 1, updated_at=utcnow())
        )
    else:
        draft_id = await add(
            connection,
            WorkflowDraft,
            owner_user_id=actor.user_id,
            request_id=request["request_id"],
            draft_kind="review",
            step="preview",
            payload=payload,
        )
    result = draft_dto(await one(connection, WorkflowDraft, WorkflowDraft.draft_id == draft_id))
    return replace(result, payload=await project_effect_payload(connection, actor, result.payload))


async def _authorize_review_targets(connection: AsyncConnection, actor: Actor, effects: list[WorkflowRow]) -> None:
    """Lock effect targets in stable order and require administrative access."""
    for character_id in sorted({effect["character_id"] for effect in effects}):
        await load_character_context(connection, actor, character_id, admin=True, lock=True)


async def _approved_inventory_changes(connection: AsyncConnection, request: RequestDTO) -> list[WorkflowRow]:
    """Read accepted snapshots only for effect targets visible in this review."""
    inventory = RequestInventoryEffect
    character_ids = {effect["character_id"] for effect in request.effects if effect["kind"] == "inventory"}
    if not character_ids:
        return []
    rows = (
        await connection.execute(
            sa.select(inventory.__table__)
            .where(inventory.request_id == request.request_id, inventory.character_id.in_(character_ids))
            .order_by(inventory.effect_id)
        )
    ).mappings()
    return [
        {
            "effect": {
                "kind": "inventory",
                "character_id": row["character_id"],
                "action": row["action"],
                "inventory_item_id": row["inventory_item_id"],
                "item_template_id": row["item_template_id"],
                "changes": row["changes"],
            },
            "before": row["before_state"],
            "after": row["after_state"],
        }
        for row in rows
        if row["before_state"] is not None or row["after_state"] is not None
    ]


async def _profile_before_approval(connection: AsyncConnection, row: WorkflowRow, snapshot: WorkflowRow) -> WorkflowRow:
    """Capture the original values under the held character lock for future reviews."""
    if row["request_type"] != "character_profile" or row["subject_character_id"] is None:
        return {}
    character = await one(connection, Character, Character.character_id == row["subject_character_id"])
    fields = (*PLAYER_PROFILE_FIELDS, *ADMIN_PROFILE_FIELDS, "village_id", "biography", "notes")
    return {
        key: str(character[key]) if key in {"height_cm", "weight_kg"} and character[key] is not None else character[key]
        for key in fields
        if key in snapshot
    }


class RequestModeration:
    """Prepare review drafts and atomically decide requests."""

    def __init__(self, operations: OperationFactory) -> None:
        """Bind the application transaction factory."""
        self._operations = operations

    async def get_review_card(self, *, telegram_id: int, request_id: int) -> DecisionPreview:
        """Return a validated, non-mutating preview of the reviewer's draft."""
        return await self.preview_decision(telegram_id=telegram_id, request_id=request_id)

    # pylint: disable-next=too-many-arguments
    async def save_review_draft(
        self,
        *,
        telegram_id: int,
        request_id: int,
        snapshot: WorkflowRow | None = None,
        effects: list[WorkflowRow] | None = None,
        resolutions: WorkflowRow | None = None,
        expected_revision: int | None = None,
        expected_version: int | None = None,
    ) -> DraftDTO:
        """Update a separate reviewer draft without mutating submitted material."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            conn, actor = (operation.connection, operation.actor)
            row = await load_request_context(conn, actor, request_id, review=True, lock=True)
            if row["status"] != "pending":
                raise ConflictError(copy_text("workflow.moderation.RequestModeration.save_review_draft.text_01"))
            draft = await load_review_draft(conn, actor, row, lock=True)
            if expected_revision is None:
                expected_revision = expected_version
            if expected_revision is not None and expected_revision != draft["revision"]:
                raise ConflictError(copy_text("state.load_draft.text_02"))
            payload = deepcopy(draft["payload"])
            if snapshot is not None:
                canonical = validate_review_snapshot(actor, row, await load_request_payload(conn, row), snapshot)
                if canonical != payload["snapshot"]:
                    payload["resolutions"] = retain_resolutions(payload["snapshot"], canonical, payload["resolutions"])
                payload["snapshot"] = canonical
            if effects is not None:
                if row["request_type"] == "character_registration" and effects:
                    raise ApplicationValidationError(
                        copy_text("registration.access.validate_registration_decision.text_02")
                    )
                payload["effects"] = normalize_effects(effects)
            if resolutions is not None:
                payload["resolutions"] = validate_resolutions(resolutions)
            await _authorize_review_targets(conn, actor, payload["effects"])
            return await _save_review_payload(conn, actor, row, draft, payload)

    async def confirm_import_clan(self, *, telegram_id: int, request_id: int, expected_revision: int) -> DraftDTO:
        """Record the scoped reviewer's confirmation without altering the approved registration."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            conn, actor = operation.connection, operation.actor
            row = await load_request_context(conn, actor, request_id, review=True, lock=True)
            if (
                row["status"] != "pending"
                or row["request_type"] != "character_profile"
                or row["subject_character_id"] is not None
            ):
                raise ConflictError(copy_text("registration.dossier_confirm_clan_unavailable"))
            draft = await load_review_draft(conn, actor, row, lock=True)
            if expected_revision != draft["revision"]:
                raise ConflictError(copy_text("state.load_draft.text_02"))
            payload = deepcopy(draft["payload"])
            payload["registration_clan_correction"] = await import_clan_correction(conn, actor, row, payload)
            return await _save_review_payload(conn, actor, row, draft, payload)

    async def preview_decision(self, *, telegram_id: int, request_id: int) -> DecisionPreview:
        """Validate the current review snapshot and project its effects without writes."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            conn, actor = (operation.connection, operation.actor)
            row = await load_request_context(conn, actor, request_id, review=True)
            draft = await load_review_draft(conn, actor, row)
            payload = draft["payload"]
            before = {}
            if row["subject_character_id"] is not None:
                before = await one(conn, Character, Character.character_id == row["subject_character_id"])
            request = await load_request_view(conn, row, viewer=actor)
            issues, changes = [], []
            after = None
            if request.status == "pending":
                issues = await validate_decision(conn, actor, row, payload)
                if not issues:
                    changes = await preview_effects(conn, actor, payload.get("effects", []))
            elif request.status == "approved":
                changes = await _approved_inventory_changes(conn, request)
                if row["request_type"] == "character_profile" and row["subject_character_id"] is not None:
                    accepted = await one(conn, ApprovedDossier, ApprovedDossier.request_id == request_id)
                    before = (accepted["snapshot"] if accepted else {}).get("before_profile", {})
                    after = request.reviewed_payload
            projected = await project_effect_payload(conn, actor, payload)
            return DecisionPreview(
                request,
                draft["revision"],
                projected["snapshot"],
                tuple(projected["effects"]),
                projected["resolutions"],
                before,
                deepcopy(after if after is not None else projected["snapshot"]),
                tuple(issues),
                tuple(changes),
            )

    async def validate_effects(self, *, telegram_id: int, effects: list[WorkflowRow] | None) -> tuple[str, ...]:
        """Validate proposed effects using administration rights, allowing own proposals."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            return tuple(await inspect_effects(operation.connection, operation.actor, effects))

    async def preview_effects(self, *, telegram_id: int, effects: list[WorkflowRow] | None) -> tuple[WorkflowRow, ...]:
        """Project proposed effects without applying them."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            return tuple(await preview_effects(operation.connection, operation.actor, effects))

    async def approve_request(
        self,
        *,
        telegram_id: int,
        request_id: int,
        expected_revision: int | None = None,
        expected_version: int | None = None,
    ) -> RequestDTO:
        """Apply a decision, close reviews and enqueue notifications in one transaction."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            conn, actor = (operation.connection, operation.actor)
            row = await load_request_context(conn, actor, request_id, review=True, lock=True)
            if row["status"] == "approved":
                return await load_request_view(conn, row, viewer=actor)
            if row["status"] != "pending":
                raise ConflictError(copy_text("workflow.moderation.RequestModeration.approve_request.text_01"))
            draft = await load_review_draft(conn, actor, row, lock=True)
            expected = expected_revision if expected_revision is not None else expected_version
            if expected is not None and draft["revision"] != expected:
                raise ConflictError(copy_text("workflow.moderation.RequestModeration.approve_request.text_02"))
            # Decision locks follow Request -> review -> owner -> sorted Character IDs.
            # Locking the owner first serializes attempts to restore another playing character.
            if row["request_type"] in {"character_profile", "character_registration"}:
                await one(conn, TelegramUser, TelegramUser.user_id == row["owner_user_id"], lock=True)
            character_ids = {effect["character_id"] for effect in draft["payload"].get("effects", [])}
            if row.get("resolved_character_id") is not None:
                character_ids.add(row["resolved_character_id"])
            for character_id in sorted(character_ids):
                await one(conn, Character, Character.character_id == character_id, lock=True)
            # A concurrent transfer may have changed scope before the character locks were acquired.
            row = await load_request_context(conn, actor, request_id, review=True)
            payload = draft["payload"]
            before_profile = await _profile_before_approval(conn, row, payload["snapshot"])
            await apply_decision(conn, actor, row, payload)
            accepted = {**payload, "before_profile": before_profile} if before_profile else payload
            await add(conn, ApprovedDossier, request_id=request_id, schema_version=1, snapshot=accepted)
            await conn.execute(
                sa.update(Request)
                .where(Request.request_id == request_id)
                .values(status="approved", reviewer_user_id=actor.user_id, decided_at=utcnow())
            )
            await close_reviews(conn, request_id)
            result = await load_request_view(conn, await load_request_context(conn, actor, request_id), viewer=actor)
            next_action = None
            if row["request_type"] == "character_registration":
                next_action = {"kind": "upload_dossier"}
            elif row["request_type"] == "character_profile" and row["subject_character_id"] is None:
                if result.result_character_id:
                    next_action = {"kind": "open_character", "character_id": result.result_character_id}
            await notify(
                conn,
                request_id=request_id,
                recipient_user_id=row["submitter_user_id"],
                event_type="request_approved",
                next_action=next_action,
                text=(
                    f"Анкета и происхождение подтверждены по заявке №{request_id}. Теперь можно загрузить досье."
                    if row["request_type"] == "character_registration"
                    else f"Заявка №{request_id} одобрена."
                ),
            )
            affected_owners = {row["owner_user_id"]}
            if character_ids:
                affected_owners.update(
                    (await conn.execute(sa.select(Character.user_id).where(Character.character_id.in_(character_ids))))
                    .scalars()
                    .all()
                )
            dossier_changed = row["request_type"] == "character_profile" or (
                row["request_type"] == "manual_adjustment" and bool(payload.get("effects"))
            )
            for owner_id in affected_owners - {row["submitter_user_id"]}:
                character_id = row["resolved_character_id"] if owner_id == row["owner_user_id"] else None
                dossier_action = (
                    {"kind": "open_character", "character_id": character_id}
                    if dossier_changed and character_id is not None
                    else None
                )
                await notify(
                    conn,
                    request_id=request_id,
                    recipient_user_id=owner_id,
                    event_type="request_approved",
                    next_action=dossier_action,
                    text=(
                        copy_text("notifications.dossier.changed", request_id=request_id)
                        if dossier_changed
                        else f"По заявке №{request_id} подтверждены изменения вашего персонажа."
                    ),
                )
            return result

    async def reject_request(self, *, telegram_id: int, request_id: int, reason: str) -> RequestDTO:
        """Reject a pending request with a reason and an atomic outbox notification."""
        if not isinstance(reason, str) or not reason.strip():
            raise ApplicationValidationError(copy_text("workflow.moderation.RequestModeration.reject_request.text_01"))
        async with self._operations.by_telegram_id(telegram_id) as operation:
            conn, actor = (operation.connection, operation.actor)
            row = await load_request_context(conn, actor, request_id, review=True, lock=True)
            if row["status"] == "rejected":
                return await load_request_view(conn, row, viewer=actor)
            if row["status"] != "pending":
                raise ConflictError(copy_text("workflow.moderation.RequestModeration.reject_request.text_02"))
            await conn.execute(
                sa.update(Request)
                .where(Request.request_id == request_id)
                .values(
                    status="rejected",
                    reviewer_user_id=actor.user_id,
                    decided_at=utcnow(),
                    decision_comment=reason.strip(),
                )
            )
            await close_reviews(conn, request_id)
            await notify(
                conn,
                request_id=request_id,
                recipient_user_id=row["submitter_user_id"],
                event_type="request_rejected",
                text=f"Заявка №{request_id} отклонена. Причина: {reason.strip()}",
            )
            return await load_request_view(conn, await load_request_context(conn, actor, request_id), viewer=actor)
