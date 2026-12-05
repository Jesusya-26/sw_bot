"""Transactional creation and cancellation of player and administrator submissions."""

import json
from base64 import urlsafe_b64encode
from datetime import datetime
from hashlib import sha256
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from sw_bot.application.errors import ApplicationValidationError, CharacterUnavailableError, ConflictError
from sw_bot.application.identity import Actor
from sw_bot.application.operations import OperationFactory
from sw_bot.application.policies import require_owner, require_village_admin
from sw_bot.database.models import (
    CharacterProfileRequestDetail,
    PostRequestDetail,
    Request,
    RequestPayload,
)
from sw_bot.messages import text as copy_text
from sw_bot.modules.economy.effects import normalize_effects
from sw_bot.modules.registration.access import require_clan_for_village
from sw_bot.modules.shinobipass.access import require_membership
from sw_bot.modules.workflow.access import WorkflowRow, load_character_context, load_request_context
from sw_bot.modules.workflow.contracts import (
    POST_PURPOSES,
    RequestDTO,
    normalize_post_batch,
    normalize_post_url,
    post_links,
    stored_post_identity,
)
from sw_bot.modules.workflow.profiles import (
    ADMIN_PROFILE_FIELDS,
    PLAYER_PROFILE_FIELDS,
    check_player_fields,
    player_profile_candidate,
    profile_snapshot,
)
from sw_bot.modules.workflow.proposals import project_proposal
from sw_bot.modules.workflow.queries import find_submission_retry, load_request_view
from sw_bot.modules.workflow.storage import accepted_post_identities, add, close_reviews, notify_reviewers, utcnow
from sw_bot.shared.errors.common import AccessDeniedError


async def _workspace_submission_key(connection, actor, kind, identifier, payload):
    """Bind a browser retry to the same operation and payload using the existing unique index."""
    draft_key = sha256(str(identifier).encode()).hexdigest()[:32]
    prefix = f"player:{kind}:{draft_key}:"
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    fingerprint = urlsafe_b64encode(sha256(encoded).digest()).decode().rstrip("=")
    key = prefix + fingerprint
    previous = (
        await connection.execute(
            sa.select(Request.submission_key).where(
                Request.submitter_user_id == actor.user_id, Request.submission_key.startswith(prefix)
            )
        )
    ).scalar_one_or_none()
    if previous is not None and previous != key:
        raise ConflictError("Нельзя повторить отправку с изменёнными данными. Проверь заявку заново.")
    return key


async def _player_character(connection, actor, character_id, *, lock=False):
    """Check current entitlement and ownership independently of administrative role grants."""
    await require_membership(connection, actor.user_id)
    character = await load_character_context(connection, actor, character_id, lock=lock)
    require_owner(actor, character["user_id"], entity="character", entity_id=character_id)
    if character["status"] != "active":
        raise CharacterUnavailableError(character_id)
    return character


async def _workspace_character(connection, actor, character_id, *, administrative=False, lock=False):
    """Keep staff edits within current village scope and owner edits within player access."""
    if not administrative:
        return await _player_character(connection, actor, character_id, lock=lock)
    character = await load_character_context(connection, actor, character_id, admin=True, lock=lock)
    if character["status"] != "active":
        raise CharacterUnavailableError(character_id)
    return character


# pylint: disable-next=too-many-arguments
async def create_request_header(
    connection: AsyncConnection,
    actor: Actor,
    *,
    request_type: str,
    character: WorkflowRow | None,
    submission_key: str | None,
    description: str | None = None,
    external_url: str | None = None,
    basis_post_id: int | None = None,
) -> int:
    """Insert a pending request header inside the caller-owned transaction."""
    return await add(
        connection,
        Request,
        request_type=request_type,
        submitter_user_id=actor.user_id,
        subject_character_id=character["character_id"] if character else None,
        subject_village_id=character["village_id"] if character else None,
        submission_key=submission_key,
        submitter_comment=description,
        external_url=external_url,
        basis_post_id=basis_post_id,
    )


async def _ensure_posts_available(connection: AsyncConnection, character_id: int, urls: list[str]) -> None:
    """Reject collisions with accepted posts or any link in a pending submission."""
    accepted = await accepted_post_identities(connection, character_id)
    pending = (
        await connection.execute(
            sa.select(PostRequestDetail.url, RequestPayload.snapshot)
            .select_from(Request)
            .outerjoin(PostRequestDetail, Request.request_id == PostRequestDetail.request_id)
            .outerjoin(RequestPayload, RequestPayload.request_id == Request.request_id)
            .where(
                Request.subject_character_id == character_id,
                Request.status == "pending",
                Request.request_type.in_(("post", "manual_adjustment")),
            )
        )
    ).all()
    queued = {
        stored_post_identity(link) for url, snapshot in pending for link in post_links({**(snapshot or {}), "url": url})
    }
    for number, url in enumerate(urls, 1):
        if url in accepted or url in queued:
            if len(urls) > 1:
                raise ConflictError(f"Ссылка {number} уже есть в принятых постах или ожидает проверки.")
            message = (
                copy_text("workflow.submissions._ensure_post_available.text_01")
                if url in accepted
                else copy_text("workflow.submissions._ensure_post_available.text_02")
            )
            raise ConflictError(message)


async def _store_post_proposal(connection, actor, character_id, request_id, urls, requested_changes):
    """Record a link batch and any author changes under the same request."""
    snapshot = {"post_urls": urls} if len(urls) > 1 else {}
    if requested_changes:
        _, changes = await project_proposal(connection, actor, character_id, requested_changes, lock=True)
        snapshot["effects"] = [change["effect"] for change in changes]
    await add(
        connection,
        RequestPayload,
        request_id=request_id,
        schema_version=1,
        snapshot=snapshot,
    )


async def _write_post_request(connection, actor, character, *, key, url, post_type, posted_at, comment):
    """Store the existing moderation header and post detail together."""
    request_id = await create_request_header(
        connection,
        actor,
        request_type="post",
        character=character,
        submission_key=key,
        description=comment,
        external_url=url,
    )
    await add(
        connection,
        PostRequestDetail,
        request_id=request_id,
        character_id=character["character_id"],
        post_type=post_type,
        url=url,
        posted_at=posted_at,
        comment=comment,
    )
    return request_id


# Keep administrative mode and notification routing explicit for the same request writer.
# pylint: disable-next=too-many-arguments
async def _persist_profile(
    connection, actor, character, snapshot, *, key, status_change=False, recipient_user_ids=None
):
    """Use the same revision-bound request detail and notification path for both transports."""
    request_id = await create_request_header(
        connection, actor, request_type="character_profile", character=character, submission_key=key
    )
    await add(
        connection,
        CharacterProfileRequestDetail,
        request_id=request_id,
        operation="status_change" if status_change else "update",
        owner_user_id=character["user_id"],
        is_active=snapshot["status"] == "active",
        expected_profile_version=character["profile_version"],
        **snapshot,
    )
    await notify_reviewers(connection, request_id, character["village_id"], recipient_user_ids)
    return await load_request_view(connection, await load_request_context(connection, actor, request_id), viewer=actor)


class RequestSubmissions:
    """Create immutable submissions and cancel pending owned requests."""

    def __init__(self, operations: OperationFactory) -> None:
        """Bind the application transaction factory."""
        self._operations = operations

    # Preserve the post and its optional changes in the same visible transaction.
    # pylint: disable-next=too-many-arguments,too-many-locals
    async def submit_post(
        self,
        *,
        telegram_id: int,
        character_id: int,
        url: str | list[str],
        post_type: str,
        submission_key: str | None = None,
        posted_at: datetime | None = None,
        comment: str | None = None,
        content: str | None = None,
        requested_changes: list[WorkflowRow] | None = None,
        recipient_user_ids: list[int] | None = None,
        player_submission_key: str | UUID | None = None,
    ) -> RequestDTO:
        """Submit an owned active character's post exactly once per submission key."""
        urls = normalize_post_batch(url, post_type) if isinstance(url, list) else [normalize_post_url(url)]
        if post_type not in {"solo", "co_role"}:
            raise ApplicationValidationError(copy_text("workflow.submissions.RequestSubmissions.submit_post.text_01"))
        submission_key = submission_key or str(uuid4())
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            conn, actor = (operation.connection, operation.actor)
            if player_submission_key is not None:
                character = await _player_character(conn, actor, character_id, lock=True)
                submission_key = await _workspace_submission_key(
                    conn,
                    actor,
                    "post",
                    player_submission_key,
                    [character_id, urls if len(urls) > 1 else urls[0], post_type, comment],
                )
            retry = await find_submission_retry(conn, actor, submission_key, "post")
            if retry:
                return retry
            if player_submission_key is None:
                character = await load_character_context(conn, actor, character_id, lock=True)
                require_owner(actor, character["user_id"], entity="character", entity_id=character_id)
                if character["status"] != "active":
                    raise ConflictError(copy_text("workflow.submissions.RequestSubmissions.submit_post.text_02"))
            await _ensure_posts_available(conn, character_id, urls)
            request_id = await _write_post_request(
                conn,
                actor,
                character,
                key=submission_key,
                url=urls[0],
                post_type=post_type,
                posted_at=posted_at or utcnow(),
                comment=comment or content,
            )
            await notify_reviewers(conn, request_id, character["village_id"], recipient_user_ids)
            if requested_changes or len(urls) > 1:
                await _store_post_proposal(conn, actor, character_id, request_id, urls, requested_changes)
            return await load_request_view(conn, await load_request_context(conn, actor, request_id), viewer=actor)

    # pylint: disable-next=too-many-arguments
    async def submit_player_post(
        self,
        *,
        telegram_id: int,
        character_id: int,
        url: str,
        post_type: str,
        submission_key: str | UUID,
        comment: str | None = None,
    ) -> RequestDTO:
        """Use the existing post workflow with a membership-checked browser retry key."""
        return await self.submit_post(
            telegram_id=telegram_id,
            character_id=character_id,
            url=url,
            post_type=post_type,
            comment=comment,
            player_submission_key=submission_key,
        )

    async def submit_player_posts(
        self,
        *,
        telegram_id,
        character_id,
        urls,
        post_type,
        submission_key,
        purpose=None,
        comment=None,
    ) -> RequestDTO:
        """Queue every link as one request and notify reviewers once about the batch."""
        urls = normalize_post_batch(urls, post_type)
        if purpose is not None and purpose not in POST_PURPOSES:
            raise ApplicationValidationError("Проверь выбранную цель.")
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            conn, actor = operation.connection, operation.actor
            character = await _player_character(conn, actor, character_id, lock=True)
            payload = [character_id, urls, post_type, purpose, comment]
            key = await _workspace_submission_key(conn, actor, "post-batch", submission_key, payload)
            if retry := await find_submission_retry(conn, actor, key, "post"):
                return retry
            await _ensure_posts_available(conn, character_id, urls)
            request_id = await _write_post_request(
                conn,
                actor,
                character,
                key=key,
                url=urls[0],
                post_type=post_type,
                posted_at=utcnow(),
                comment=comment,
            )
            await add(
                conn,
                RequestPayload,
                request_id=request_id,
                schema_version=1,
                snapshot={"post_urls": urls, **({"post_purpose": purpose} if purpose else {})},
            )
            await notify_reviewers(conn, request_id, character["village_id"])
            row = await load_request_context(conn, actor, request_id)
            return await load_request_view(conn, row, viewer=actor)

    async def preview_player_profile(
        self,
        *,
        telegram_id: int,
        character_id: int,
        profile_version: int,
        changes: WorkflowRow,
        administrative: bool = False,
    ) -> dict:
        """Validate a player's edit without persisting a draft or submitting a request."""
        check_player_fields(changes)
        async with self._operations.by_telegram_id(telegram_id) as operation:
            character = await _workspace_character(
                operation.connection, operation.actor, character_id, administrative=administrative
            )
            _, differences = player_profile_candidate(character, profile_version, changes)
            return differences

    # pylint: disable-next=too-many-arguments
    async def submit_player_profile(
        self,
        *,
        telegram_id: int,
        character_id: int,
        profile_version: int,
        changes: WorkflowRow,
        submission_key: str | UUID,
        administrative: bool = False,
        recipient_user_ids: list[int] | None = None,
    ) -> RequestDTO:
        """Submit the exact browser edit under the current entitlement and profile lock."""
        check_player_fields(changes)
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            conn, actor = operation.connection, operation.actor
            character = await _workspace_character(conn, actor, character_id, administrative=administrative, lock=True)
            payload = [character_id, profile_version, changes]
            if recipient_user_ids is not None:
                payload.append(recipient_user_ids)
            key = await _workspace_submission_key(
                conn,
                actor,
                "staff-bio" if administrative else "profile",
                submission_key,
                payload,
            )
            retry = await find_submission_retry(conn, actor, key, "character_profile")
            if retry:
                return retry
            snapshot, _ = player_profile_candidate(character, profile_version, changes)
            return await _persist_profile(
                conn, actor, character, snapshot, key=key, recipient_user_ids=recipient_user_ids
            )

    # pylint: disable-next=too-many-arguments
    async def submit_profile_change(
        self,
        *,
        telegram_id: int,
        character_id: int,
        changes: WorkflowRow | None,
        submission_key: str | None = None,
        recipient_user_ids: list[int] | None = None,
    ) -> RequestDTO:
        """Propose a profile snapshot with an optimistic profile version."""
        return await self._submit_profile(telegram_id, character_id, changes, submission_key, False, recipient_user_ids)

    # pylint: disable-next=too-many-arguments
    async def submit_status_change(
        self,
        *,
        telegram_id: int,
        character_id: int,
        changes: WorkflowRow | None = None,
        status: str | None = None,
        submission_key: str | None = None,
        recipient_user_ids: list[int] | None = None,
        profile_version: int | None = None,
    ) -> RequestDTO:
        """Propose administrative profile changes within the actor's current scope."""
        changes = dict(changes or {})
        if status is not None:
            changes["status"] = status
        return await self._submit_profile(
            telegram_id,
            character_id,
            changes,
            submission_key,
            True,
            recipient_user_ids,
            profile_version=profile_version,
        )

    # pylint: disable-next=too-many-arguments,too-many-positional-arguments
    async def _submit_profile(
        self,
        telegram_id: int,
        character_id: int,
        changes: WorkflowRow | None,
        submission_key: str | None,
        status_change: bool,
        recipient_user_ids: list[int] | None = None,
        *,
        profile_version: int | None = None,
    ) -> RequestDTO:
        """Persist a full proposed profile after checking field-level permissions."""
        if (
            not isinstance(changes, dict)
            or not changes
            or set(changes) - (PLAYER_PROFILE_FIELDS | ADMIN_PROFILE_FIELDS | {"village_id"})
        ):
            raise ApplicationValidationError(
                copy_text("workflow.submissions.RequestSubmissions._submit_profile.text_01")
            )
        key = submission_key or str(uuid4())
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            conn, actor = (operation.connection, operation.actor)
            if profile_version is None:
                retry = await find_submission_retry(conn, actor, key, "character_profile")
                if retry:
                    return retry
            character = await load_character_context(conn, actor, character_id, lock=True)
            if set(changes) & (ADMIN_PROFILE_FIELDS | {"village_id"}) or status_change:
                require_village_admin(actor, character["village_id"])
            elif actor.user_id != character["user_id"]:
                require_village_admin(actor, character["village_id"])
            if "village_id" in changes and (not actor.is_superadmin):
                raise AccessDeniedError(character_id, "village_transfer")
            if profile_version is None:
                snapshot = profile_snapshot(character, changes)
            else:
                key = await _workspace_submission_key(
                    conn, actor, "staff-status", key, [character_id, profile_version, changes, recipient_user_ids]
                )
                if retry := await find_submission_retry(conn, actor, key, "character_profile"):
                    return retry
                snapshot, _ = player_profile_candidate(character, profile_version, changes)
            if snapshot["clan_id"] != character["clan_id"]:
                await require_clan_for_village(conn, snapshot["clan_id"], snapshot["village_id"])
            return await _persist_profile(
                conn,
                actor,
                character,
                snapshot,
                key=key,
                status_change=status_change,
                recipient_user_ids=recipient_user_ids,
            )

    # pylint: disable-next=too-many-arguments,too-many-locals
    async def submit_adjustment(
        self,
        *,
        telegram_id: int,
        character_id: int,
        effects: list[WorkflowRow] | None,
        description: str | None,
        submission_key: str | None = None,
        recipient_user_ids: list[int] | None = None,
    ) -> RequestDTO:
        """Submit scoped manual effects for later atomic approval."""
        normalized = normalize_effects(effects)
        if not isinstance(description, str) or not description.strip():
            raise ApplicationValidationError(
                copy_text("workflow.submissions.RequestSubmissions.submit_adjustment.text_01")
            )
        key = submission_key or str(uuid4())
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            conn, actor = (operation.connection, operation.actor)
            retry = await find_submission_retry(conn, actor, key, "manual_adjustment")
            if retry:
                return retry
            character = await load_character_context(conn, actor, character_id, admin=True, lock=True)
            for effect in normalized:
                await load_character_context(conn, actor, effect["character_id"], admin=True)
            request_id = await create_request_header(
                conn,
                actor,
                request_type="manual_adjustment",
                character=character,
                submission_key=key,
                description=description.strip(),
            )
            await add(conn, RequestPayload, request_id=request_id, schema_version=1, snapshot={"effects": normalized})
            await notify_reviewers(conn, request_id, character["village_id"], recipient_user_ids)
            return await load_request_view(conn, await load_request_context(conn, actor, request_id), viewer=actor)

    async def cancel_request(self, *, telegram_id: int, request_id: int) -> RequestDTO:
        """Cancel an owned pending request while serializing competing decisions."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            conn, actor = (operation.connection, operation.actor)
            row = await load_request_context(conn, actor, request_id, lock=True)
            require_owner(actor, row["submitter_user_id"], entity="request", entity_id=request_id)
            if row["status"] == "cancelled":
                return await load_request_view(conn, row, viewer=actor)
            if row["status"] != "pending":
                raise ConflictError(copy_text("workflow.submissions.RequestSubmissions.cancel_request.text_01"))
            await conn.execute(
                sa.update(Request)
                .where(Request.request_id == request_id)
                .values(status="cancelled", decided_at=utcnow())
            )
            await close_reviews(conn, request_id)
            return await load_request_view(conn, await load_request_context(conn, actor, request_id), viewer=actor)
