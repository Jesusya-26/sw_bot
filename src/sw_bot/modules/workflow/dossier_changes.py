"""Preview dossier proposals and submit them to the shared moderation queue."""

from dataclasses import asdict
from decimal import Decimal
from uuid import uuid4

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.messages import text as copy_text
from sw_bot.modules.conversations.service import consume_telegram_draft
from sw_bot.modules.dossiers.target_text import HEADINGS, PROFILE
from sw_bot.modules.economy.effects import positive_id
from sw_bot.modules.workflow.access import load_character_context, load_request_context
from sw_bot.modules.workflow.contracts import RequestDTO, normalize_post_batch, normalize_post_url, stored_post_identity
from sw_bot.modules.workflow.proposals import project_proposal
from sw_bot.modules.workflow.queries import find_submission_retry, load_request_view
from sw_bot.modules.workflow.section_edits import (
    SECTIONS,
    raw_owner_effects,
    review_dossier,
    review_section,
    search_section_catalog,
    section_snapshot,
)
from sw_bot.modules.workflow.storage import add, eligible_recipients, notify_reviewers, one
from sw_bot.modules.workflow.submissions import (
    _ensure_posts_available,
    _workspace_character,
    _workspace_submission_key,
    create_request_header,
)
from sw_bot.modules.workflow.target_dossier import (
    TargetExport,
    compare_target,
    digest,
    owned_character,
    proposal_proof,
    render_target,
    target_data,
)
from sw_bot.modules.workflow.target_puppets import target_puppet_preview


async def _basis(connection, character_id, post_id, url):
    """Resolve a player-owned approved post as evidence or use the supplied external URL."""
    if post_id is None:
        return url
    post = await one(connection, db.CharacterPost, db.CharacterPost.post_id == positive_id(post_id))
    if not post or post["character_id"] != character_id or post["status"] != "approved":
        raise ApplicationValidationError(
            copy_text("workflow.dossier_changes.DossierChangeService.submit_change.text_02")
        )
    if url and url != stored_post_identity(post["normalized_url"]):
        raise ApplicationValidationError(
            copy_text("workflow.dossier_changes.DossierChangeService.submit_change.text_03")
        )
    return post["normalized_url"]


async def _target_character(connection, actor, character_id, *, administrative=False, raw=False, lock=False):
    """Resolve the current role and subject for every target editing operation."""
    if administrative or raw:
        return await _workspace_character(connection, actor, character_id, administrative=administrative, lock=lock)
    return await owned_character(connection, actor, character_id, lock=lock)


class DossierChangeService:
    """Keep proposed changes separate from the administrator's final decision."""

    def __init__(self, operations: OperationFactory, *, normalize_export=None):
        """Bind dossier-change submission to actor-scoped workflow operations."""
        self._operations = operations
        self._normalize_export = normalize_export

    async def get_target_text(self, *, telegram_id, character_id, administrative=False):
        """Return current editable values with stable record identifiers."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            character = await _target_character(
                operation.connection, operation.actor, character_id, administrative=administrative
            )
            data = await target_data(operation.connection, operation.actor, character, HEADINGS)
            return render_target(character, data)

    async def preview_target(self, *, telegram_id, character_id, text, player_export=None, administrative=False):
        """Compare a desired dossier with the current active character without writing changes."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            character = await _target_character(
                operation.connection,
                operation.actor,
                character_id,
                administrative=administrative,
                raw=bool(player_export),
            )
            return await compare_target(
                operation,
                character,
                text,
                TargetExport(self._normalize_export, player_export, raw_owner_effects),
                administrative=administrative,
            )

    async def submit_target(
        self,
        *,
        telegram_id,
        character_id,
        text,
        proof,
        reason,
        submission_key=None,
        basis_post_id=None,
        basis_url=None,
        recipient_user_ids=None,
        telegram_draft: tuple[int, int] | None = None,
        player_export=None,
        post_urls=(),
        post_type="solo",
        administrative=False,
    ):
        """Rebuild the confirmed diff under a character lock and create one moderated request."""
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 10000:
            raise ApplicationValidationError(
                copy_text("workflow.dossier_changes.DossierChangeService.submit_change.text_01")
            )
        basis_url = normalize_post_url(basis_url) if basis_url else None
        new_posts = (
            {"post_urls": normalize_post_batch(post_urls, post_type), "post_type": post_type} if post_urls else {}
        )
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            connection, actor = operation.connection, operation.actor
            character = await _target_character(
                connection, actor, character_id, administrative=administrative, raw=bool(player_export), lock=True
            )
            workflow = "raw-dossier" if player_export else "target"
            if administrative:
                workflow = "staff-raw" if player_export else "staff-target"
            key = await _workspace_submission_key(
                connection,
                actor,
                workflow,
                submission_key or uuid4(),
                {
                    "character": character_id,
                    "text": digest(text),
                    "proof": proof,
                    "reason": reason,
                    "post": basis_post_id,
                    "url": basis_url,
                    "recipients": recipient_user_ids,
                    **new_posts,
                },
            )
            if retry := await find_submission_retry(connection, actor, key, "manual_adjustment"):
                return retry
            preview = await compare_target(
                operation,
                character,
                text,
                TargetExport(self._normalize_export, player_export, raw_owner_effects),
                lock=True,
                administrative=administrative,
            )
            if preview["proof"] != proof:
                raise ConflictError("Досье изменилось. Сравни его ещё раз перед отправкой.")
            if not preview["changes"]:
                raise ApplicationValidationError("В заявке нет изменений.")
            basis_url = await _basis(connection, character_id, basis_post_id, basis_url)
            if new_posts:
                await _ensure_posts_available(connection, character_id, new_posts["post_urls"])
            profile = {}
            for row in preview["changes"]:
                if row["effect"]["kind"] == "profile":
                    before, after = row["before"], row["after"]
                    profile[row["effect"]["field"]] = {
                        "before": str(before) if isinstance(before, Decimal) else before,
                        "after": str(after) if isinstance(after, Decimal) else after,
                    }
            target = {"target_dossier": True, "target_game_proof": preview["game_proof"], **new_posts}
            if administrative:
                target["target_owner_user_id"] = character["user_id"]
            if profile:
                target.update(target_profile=profile, expected_profile_version=character["profile_version"])
            puppets = preview.get("puppets", [])
            if puppets:
                target["target_puppets"] = puppets
            differences = preview.get("display_changes") or [
                {"label": PROFILE[field], **change} for field, change in profile.items()
            ]
            differences = [*differences, *(target_puppet_preview(puppet) for puppet in puppets)]
            if telegram_draft is not None:
                await consume_telegram_draft(connection, actor.user_id, telegram_draft)
            return await _persist_proposal(
                connection,
                actor,
                character,
                key=key,
                description=reason.strip(),
                basis_post_id=basis_post_id,
                basis_url=basis_url,
                recipient_user_ids=recipient_user_ids,
                target=target,
                differences=differences or None,
                effects=[effect for effect in preview["effects"] if effect["kind"] != "profile"],
            )

    async def player_section(self, *, telegram_id, character_id, section, administrative=False):
        """Read editable fields without inheriting an administrator's wider scope."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            character = await _workspace_character(
                operation.connection, operation.actor, character_id, administrative=administrative
            )
            return await section_snapshot(operation.connection, operation.actor, character, section)

    async def player_catalog(self, *, telegram_id, character_id, kind, query, administrative=False):
        """Suggest catalog records for the player's active character."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            character = await _workspace_character(
                operation.connection, operation.actor, character_id, administrative=administrative
            )
            return await search_section_catalog(
                operation.connection, operation.actor, character, kind, query, administrative=administrative
            )

    async def notification_recipients(self, *, telegram_id, character_id, administrative=False):
        """List the reviewers eligible to receive a notification for this dossier."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            character = await _workspace_character(
                operation.connection, operation.actor, character_id, administrative=administrative
            )
            return await eligible_recipients(
                operation.connection, character["village_id"], owner_user_id=character["user_id"]
            )

    async def player_post_sources(self, *, telegram_id, character_id, before=None, limit=21):
        """List approved sources for the active owner's dossier requests."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            conn, actor = operation.connection, operation.actor
            await _workspace_character(conn, actor, character_id)
            post = db.CharacterPost
            payload = db.RequestPayload
            query = (
                sa.select(post.post_id, post.url, post.posted_at, post.post_type, payload.snapshot)
                .outerjoin(payload, payload.request_id == post.source_request_id)
                .where(post.character_id == character_id, post.status == "approved")
            )
            if before is not None:
                query = query.where(post.post_id < before)
            return (await conn.execute(query.order_by(post.post_id.desc()).limit(limit))).mappings().all()

    async def preview_player_section(self, *, telegram_id, edit, administrative=False):
        """Show a validated section diff without creating a request."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            character = await _workspace_character(
                operation.connection, operation.actor, edit.character_id, administrative=administrative
            )
            _, changes, proof = await review_section(
                operation.connection, operation.actor, character, edit, administrative=administrative
            )
            return changes, proof

    async def preview_player_dossier(self, *, telegram_id, edit):
        """Check all of the player's edited sections in one read transaction."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            connection, actor = operation.connection, operation.actor
            character = await _workspace_character(connection, actor, edit.character_id)
            _, differences, _, proof = await review_dossier(connection, actor, character, edit)
            return differences, proof

    async def submit_player_dossier(
        self,
        *,
        telegram_id,
        edit,
        proof,
        recipient_user_ids=None,
        basis_post_id=None,
        post_urls=(),
        post_type="solo",
    ):
        """Revalidate the complete draft and persist a single request."""
        description = "\n".join(
            filter(
                None,
                [
                    edit.reason,
                    *(
                        f"{SECTIONS[section.section][0]} — {section.reason}"
                        for section in edit.sections
                        if section.reason and section.section in SECTIONS
                    ),
                ],
            )
        )
        if len(description) > 10000:
            raise ApplicationValidationError("Сократи общий комментарий и комментарии к разделам до 10 000 знаков.")
        new_posts = (
            {"post_urls": normalize_post_batch(post_urls, post_type), "post_type": post_type} if post_urls else {}
        )
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            connection, actor = operation.connection, operation.actor
            character = await _workspace_character(connection, actor, edit.character_id, lock=True)
            key = await _workspace_submission_key(
                connection,
                actor,
                "dossier",
                edit.submission_key,
                {
                    "edit": asdict(edit),
                    "proof": proof,
                    "recipients": recipient_user_ids,
                    **({"post": basis_post_id} if basis_post_id is not None else {}),
                    **new_posts,
                },
            )
            if retry := await find_submission_retry(connection, actor, key, "manual_adjustment"):
                return retry
            effects, differences, target, current_proof = await review_dossier(
                connection, actor, character, edit, lock=True
            )
            if current_proof != proof:
                raise ConflictError("Правки изменились. Проверь изменения ещё раз перед отправкой.")
            basis_url = await _basis(connection, edit.character_id, basis_post_id, None)
            if new_posts:
                await _ensure_posts_available(connection, edit.character_id, new_posts["post_urls"])
            return await _persist_proposal(
                connection,
                actor,
                character,
                key=key,
                description=description or "Изменения досье",
                effects=effects,
                differences=differences,
                target={**target, **new_posts},
                basis_post_id=basis_post_id,
                basis_url=basis_url,
                recipient_user_ids=recipient_user_ids,
            )

    async def submit_player_section(self, *, telegram_id, edit, proof, administrative=False, recipient_user_ids=None):
        """Create one request after confirming the same validated section values."""
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            connection, actor = operation.connection, operation.actor
            character = await _workspace_character(
                connection, actor, edit.character_id, administrative=administrative, lock=True
            )
            key = await _workspace_submission_key(
                connection,
                actor,
                "staff-edit" if administrative else "section",
                edit.submission_key,
                {
                    "character_id": edit.character_id,
                    "section": edit.section,
                    "revision": edit.revision,
                    "changes": edit.changes,
                    "additions": edit.additions,
                    "reason": edit.reason,
                    "proof": proof,
                    **({"recipients": recipient_user_ids} if recipient_user_ids is not None else {}),
                },
            )
            if retry := await find_submission_retry(connection, actor, key, "manual_adjustment"):
                return retry
            effects, differences, current_proof = await review_section(
                connection, actor, character, edit, lock=True, administrative=administrative
            )
            if current_proof != proof:
                raise ConflictError("Правки изменились. Проверь изменения ещё раз перед отправкой.")
            description = edit.reason or f"Изменения в разделе «{SECTIONS[edit.section][0]}»"
            return await _persist_proposal(
                connection,
                actor,
                character,
                key=key,
                description=description,
                effects=effects,
                differences=differences,
                recipient_user_ids=recipient_user_ids,
            )

    async def list_post_changes(self, *, telegram_id: int, post_id: int) -> tuple[RequestDTO, ...]:
        """List current-scope requests that cite this accepted post without duplicating it."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            post = await one(operation.connection, db.CharacterPost, db.CharacterPost.post_id == post_id)
            if post is None:
                raise ApplicationValidationError(
                    copy_text("workflow.dossier_changes.DossierChangeService.list_post_changes.text_01")
                )
            await load_character_context(operation.connection, operation.actor, post["character_id"])
            rows = (
                await operation.connection.execute(
                    sa.select(db.Request)
                    .where(
                        db.Request.basis_post_id == post_id,
                    )
                    .order_by(db.Request.request_id.desc())
                    .limit(20)
                )
            ).mappings()
            result = [await load_request_view(operation.connection, dict(row), viewer=operation.actor) for row in rows]
            return tuple(result)

    async def preview_changes(
        self, *, telegram_id: int, character_id: int, effects: list[dict], administrative=False
    ) -> tuple[dict, ...]:
        """Show the same ordered projections used to validate an immutable proposal."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            _, changes = await project_proposal(
                operation.connection, operation.actor, character_id, effects, administrative=administrative
            )
            return tuple(changes)

    # pylint: disable-next=too-many-arguments,too-many-locals
    async def submit_change(
        self,
        *,
        telegram_id: int,
        character_id: int,
        effects: list[dict],
        reason: str,
        basis_post_id: int | None = None,
        basis_url: str | None = None,
        submission_key: str | None = None,
        recipient_user_ids: list[int] | None = None,
        expected_projection: str | None = None,
        telegram_draft: tuple[int, int] | None = None,
        administrative: bool = False,
    ) -> RequestDTO:
        """Submit owner or scoped administrator changes, with an optional accepted post."""
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 10000:
            raise ApplicationValidationError(
                copy_text("workflow.dossier_changes.DossierChangeService.submit_change.text_01")
            )
        if basis_url:
            basis_url = normalize_post_url(basis_url)
        if basis_post_id is not None:
            positive_id(basis_post_id)
        key = submission_key or str(uuid4())
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            connection, actor = operation.connection, operation.actor
            if administrative:
                await _workspace_character(connection, actor, character_id, administrative=True, lock=True)
                key = await _workspace_submission_key(
                    connection,
                    actor,
                    "development",
                    key,
                    {
                        "character": character_id,
                        "effects": effects,
                        "proof": expected_projection,
                        "reason": reason,
                        "basis": basis_url,
                        "basis_post": basis_post_id,
                        "recipients": recipient_user_ids,
                    },
                )
            retry = await find_submission_retry(connection, actor, key, "manual_adjustment")
            if retry:
                return retry
            character, changes = await project_proposal(connection, actor, character_id, effects, lock=True)
            if expected_projection is not None and proposal_proof(changes) != expected_projection:
                raise ConflictError("Досье изменилось. Проверь изменения ещё раз перед отправкой.")
            basis_url = await _basis(connection, character_id, basis_post_id, basis_url)
            if telegram_draft is not None:
                await consume_telegram_draft(connection, actor.user_id, telegram_draft)
            return await _persist_proposal(
                connection,
                actor,
                character,
                key=key,
                description=reason.strip(),
                effects=[change["effect"] for change in changes],
                basis_post_id=basis_post_id,
                basis_url=basis_url,
                recipient_user_ids=recipient_user_ids,
            )


# Keep the optional basis and delivery parameters explicit for both transports.
# pylint: disable-next=too-many-arguments
async def _persist_proposal(
    connection,
    actor,
    character,
    *,
    key,
    description,
    effects,
    basis_post_id=None,
    basis_url=None,
    recipient_user_ids=None,
    differences=None,
    target=None,
):
    """Send both Telegram and web dossier proposals to the same moderation queue."""
    request_id = await create_request_header(
        connection,
        actor,
        request_type="manual_adjustment",
        character=character,
        submission_key=key,
        description=description,
        external_url=basis_url,
        basis_post_id=basis_post_id,
    )
    snapshot = {
        "proposal_kind": "dossier_change",
        "effects": effects,
        "basis_post_id": basis_post_id,
        "basis_url": basis_url,
    }
    if target:
        snapshot.update(target)
    if differences is not None:
        snapshot["player_section_changes"] = differences
    await add(connection, db.RequestPayload, request_id=request_id, schema_version=1, snapshot=snapshot)
    await notify_reviewers(connection, request_id, character["village_id"], recipient_user_ids)
    return await load_request_view(connection, await load_request_context(connection, actor, request_id), viewer=actor)
