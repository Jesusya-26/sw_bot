"""Persistent dossier upload, correction and idempotent import submission."""

import asyncio
from copy import deepcopy
from dataclasses import asdict, dataclass

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.application.identity import Actor
from sw_bot.application.operations import OperationFactory
from sw_bot.application.policies import require_owner
from sw_bot.application.ports.documents import DocumentStore
from sw_bot.database.models import (
    Character,
    DossierImport,
    DossierImportSource,
    DossierSource,
    Request,
    WorkflowDraft,
)
from sw_bot.integrations.documents.extract import extract_text
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.service import lookup
from sw_bot.modules.dossiers.contracts import DossierSnapshot, ImportIssue, validate_snapshot
from sw_bot.modules.dossiers.parser import parse_dossier
from sw_bot.modules.registration.access import (
    bind_registration_links,
    require_existing_clan,
    require_import_registration,
    require_registration_references,
)
from sw_bot.modules.workflow.access import WorkflowRow, load_request_context
from sw_bot.modules.workflow.contracts import DraftDTO, RequestDTO
from sw_bot.modules.workflow.queries import find_submission_retry, load_request_view
from sw_bot.modules.workflow.storage import add, draft_dto, notify_reviewers, one, utcnow


def _check_source_append(draft: WorkflowRow, expected_revision: int | None) -> None:
    """Reject stale uploads and enforce the per-draft source limit before and after I/O."""
    if expected_revision is not None and expected_revision != draft["revision"]:
        raise ConflictError(copy_text("dossiers.service._check_source_append.text_01"))
    if len(draft["payload"].get("source_ids", [])) >= 30:
        raise ApplicationValidationError(copy_text("dossiers.service._check_source_append.text_02"))


@dataclass(frozen=True)
class ImportPreview:
    """The edited dossier and issues shown before immutable submission."""

    snapshot: dict | None
    issues: tuple[ImportIssue, ...]
    can_submit: bool


def _source_record_path(path: str, source: WorkflowRow | None, current: WorkflowRow) -> str | None:
    """Follow a source row's stable key or keep an unverifiable index source-scoped."""
    parts = path.split(".")
    if len(parts) < 2 or not parts[1].isdigit():
        return path
    fallback = f"source.{path}"
    section, source_index = parts[0], int(parts[1])
    source_rows = source.get(section, []) if source is not None and section in ("inventory", "features") else []
    if source_index >= len(source_rows):
        return fallback
    key = source_rows[source_index].get("key")
    if not key or sum(row.get("key") == key for row in source_rows) != 1:
        return fallback
    matches = [index for index, row in enumerate(current.get(section, [])) if row.get("key") == key]
    if not matches:
        return None
    if len(matches) != 1:
        return fallback
    parts[1] = str(matches[0])
    return ".".join(parts)


def _source_warnings(payload: WorkflowRow, current_checks: tuple[ImportIssue, ...]) -> list[ImportIssue]:
    """Retain parser diagnostics for the selected source, excluding stale validation."""
    semantic_paths = {(issue.code, issue.path) for issue in current_checks}
    for candidate in payload.get("candidates", []):
        semantic_paths.update(
            (issue.code, issue.path)
            for issue in validate_snapshot(DossierSnapshot.from_dict(candidate), for_approval=True)
        )
    warnings = []
    for source_issue in payload.get("issues", []):
        path = source_issue["path"]
        source = None
        # Modern parser diagnostics are candidate-scoped; legacy diagnostics may not be.
        parts = source_issue["path"].split(".", 2)
        if len(parts) == 3 and parts[0] == "candidates" and parts[1].isdigit():
            candidate_index = int(parts[1])
            if payload.get("selected") is not None and candidate_index != payload["selected"]:
                continue
            candidates = payload.get("candidates", [])
            if candidate_index == payload.get("selected") and candidate_index < len(candidates):
                source = candidates[candidate_index]
            path = parts[2]
        elif (source_issue["code"], path) in semantic_paths:
            continue
        path = _source_record_path(path, source, payload["snapshot"])
        if path is not None and source_issue["code"] != "unrecognized_text":
            warnings.append(ImportIssue(source_issue["code"], path, source_issue["message"]))
    return warnings


class DossierImportService:
    """Manage persistent imports while keeping object I/O outside database row locks."""

    def __init__(self, operations: OperationFactory, document_store: DocumentStore) -> None:
        """Bind transactions and the source document storage boundary."""
        self._operations = operations
        self._store = document_store

    # pylint: disable-next=too-many-arguments
    async def _draft(
        self,
        connection: AsyncConnection,
        actor: Actor,
        draft_id: int | None = None,
        *,
        lock: bool = False,
        allow_closed: bool = False,
        required: bool = True,
    ) -> WorkflowRow | None:
        """Load an owned import draft, optionally retaining its row lock."""
        predicates = [WorkflowDraft.draft_kind == "import"]
        if draft_id is not None:
            predicates.append(WorkflowDraft.draft_id == draft_id)
        else:
            predicates.extend([WorkflowDraft.owner_user_id == actor.user_id, WorkflowDraft.is_closed.is_(False)])
        row = await one(connection, WorkflowDraft, *predicates, lock=lock)
        if row is None:
            if draft_id is None and not required:
                return None
            raise ApplicationValidationError(copy_text("dossiers.service.DossierImportService._draft.text_01"))
        require_owner(actor, row["owner_user_id"], entity="draft", entity_id=row["draft_id"])
        if row["is_closed"] and not allow_closed:
            raise ConflictError(copy_text("state.load_draft.text_01"))
        return row

    async def _available(self, connection: AsyncConnection, actor: Actor) -> None:
        """Reject another playing character or pending initial import for this owner."""
        active = (
            await connection.execute(
                sa.select(Character.character_id).where(
                    Character.user_id == actor.user_id, Character.status == "active"
                )
            )
        ).scalar_one_or_none()
        if active is not None:
            raise ConflictError(copy_text("dossiers.service.DossierImportService._available.text_01"))
        pending = (
            await connection.execute(
                sa.select(Request.request_id)
                .join(DossierImport, DossierImport.request_id == Request.request_id)
                .where(Request.submitter_user_id == actor.user_id, Request.status == "pending")
            )
        ).scalar_one_or_none()
        if pending is not None:
            raise ConflictError(copy_text("dossiers.service.DossierImportService._available.text_02", pending=pending))

    async def start_import(self, *, telegram_id: int) -> DraftDTO:
        """Restore the open draft or create one while serializing owner onboarding."""
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            conn, actor = operation.connection, operation.actor
            await self._available(conn, actor)
            registration = await require_import_registration(conn, actor.user_id)
            draft = await self._draft(conn, actor, lock=True, required=False)
            if draft is not None and draft["payload"].get("registration_request_id") != registration.request_id:
                await conn.execute(
                    sa.update(WorkflowDraft)
                    .where(WorkflowDraft.draft_id == draft["draft_id"])
                    .values(is_closed=True, step="superseded", updated_at=utcnow())
                )
                draft = None
            if draft is not None:
                return draft_dto(draft)
            draft_id = await add(
                conn,
                WorkflowDraft,
                owner_user_id=actor.user_id,
                draft_kind="import",
                step="collecting",
                payload={
                    "registration_request_id": registration.request_id,
                    "source_ids": [],
                    "candidates": [],
                    "selected": None,
                    "snapshot": None,
                    "issues": [],
                },
            )
            return draft_dto(await self._draft(conn, actor, draft_id))

    @staticmethod
    async def _registration(connection, actor, draft):
        """A stored draft must remain bound to the owner's current unused approval."""
        identifier = draft["payload"].get("registration_request_id")
        if identifier is None:
            raise ApplicationValidationError(copy_text("dossiers.service.DossierImportService._registration.text_01"))
        return await require_import_registration(connection, actor.user_id, identifier)

    async def get_draft(self, *, telegram_id: int, draft_id: int | None = None) -> DraftDTO | None:
        """Read the owner's persistent draft without changing its revision."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            row = await self._draft(operation.connection, operation.actor, draft_id, required=False)
            return draft_dto(row) if row else None

    # pylint: disable-next=too-many-arguments,too-many-positional-arguments
    async def _save(
        self,
        connection: AsyncConnection,
        draft: WorkflowRow,
        payload: WorkflowRow,
        step: str,
        expected_revision: int | None = None,
    ) -> DraftDTO:
        """Advance a locked draft after checking the caller's expected revision."""
        if expected_revision is not None and expected_revision != draft["revision"]:
            raise ConflictError(copy_text("state.load_draft.text_02"))
        await connection.execute(
            sa.update(WorkflowDraft)
            .where(WorkflowDraft.draft_id == draft["draft_id"])
            .values(payload=payload, step=step, revision=draft["revision"] + 1, updated_at=utcnow())
        )
        return draft_dto(await one(connection, WorkflowDraft, WorkflowDraft.draft_id == draft["draft_id"]))

    # pylint: disable-next=too-many-arguments,too-many-locals
    async def add_source(
        self,
        *,
        telegram_id: int,
        draft_id: int | None,
        source_kind: str = "text",
        text: str | None = None,
        file_name: str | None = None,
        content: bytes | None = None,
        expected_revision: int | None = None,
    ) -> DraftDTO:
        """Extract and preserve a source, then append its metadata to the locked draft."""
        # Authorize before expensive extraction or storage, then recheck after remote I/O.
        async with self._operations.by_telegram_id(telegram_id) as operation:
            draft = await self._draft(operation.connection, operation.actor, draft_id)
            await self._registration(operation.connection, operation.actor, draft)
            _check_source_append(draft, expected_revision)
        if text is not None:
            if not isinstance(text, str) or not text.strip():
                raise ApplicationValidationError(copy_text("dossiers.service.DossierImportService.add_source.text_01"))
            content = text.encode("utf-8")
            file_name = file_name or "message.txt"
            source_kind = "text"
        if not isinstance(content, bytes):
            raise ApplicationValidationError(copy_text("dossiers.service.DossierImportService.add_source.text_02"))
        try:
            extracted = await asyncio.to_thread(extract_text, content, file_name or "dossier.txt")
            if not extracted.strip():
                raise ValueError("empty text")
            stored = await self._store.put(content, file_name or "dossier.txt")
        except (ValueError, UnicodeError) as exc:
            raise ApplicationValidationError(
                copy_text("dossiers.service.DossierImportService.add_source.text_03", exc=exc)
            ) from exc

        # The immutable object may remain unreferenced if SQL fails; SQL never references a failed upload.
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            conn, actor = operation.connection, operation.actor
            draft = await self._draft(conn, actor, draft_id, lock=True)
            await self._registration(conn, actor, draft)
            _check_source_append(draft, expected_revision)
            source_id = await add(
                conn,
                DossierSource,
                owner_user_id=actor.user_id,
                source_kind=source_kind,
                file_name=stored.file_name,
                storage_key=stored.storage_key,
                sha256=stored.sha256,
                byte_size=stored.byte_size,
                extracted_text=extracted,
            )
            payload = deepcopy(draft["payload"])
            payload.setdefault("source_ids", []).append(source_id)
            payload.update(candidates=[], selected=None, snapshot=None, issues=[])
            return await self._save(conn, draft, payload, "collecting", expected_revision)

    async def parse_source(
        self, *, telegram_id: int, draft_id: int | None, expected_revision: int | None = None
    ) -> DraftDTO:
        """Parse all owned sources into explicit candidates and retained parser issues."""
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            conn, actor = operation.connection, operation.actor
            draft = await self._draft(conn, actor, draft_id, lock=True)
            registration = await self._registration(conn, actor, draft)
            if expected_revision is not None and expected_revision != draft["revision"]:
                raise ConflictError(copy_text("state.load_draft.text_02"))
            ids = draft["payload"].get("source_ids", [])
            if not ids:
                raise ApplicationValidationError(
                    copy_text("dossiers.service.DossierImportService.parse_source.text_02")
                )
            fragments = []
            for source_id in ids:
                source = await one(
                    conn,
                    DossierSource,
                    DossierSource.source_id == source_id,
                    DossierSource.owner_user_id == actor.user_id,
                )
                if source is None:
                    raise ApplicationValidationError(
                        copy_text("dossiers.service.DossierImportService.parse_source.text_03")
                    )
                fragments.append(source["extracted_text"] or "")
            result = await asyncio.to_thread(parse_dossier, "\n\n".join(fragments))
            payload = deepcopy(draft["payload"])
            payload["candidates"] = [
                bind_registration_links(candidate.to_dict(), registration) for candidate in result.candidates
            ]
            payload["issues"] = [asdict(issue) for issue in result.issues]
            selected = 0 if len(result.candidates) == 1 else None
            payload["selected"] = selected
            payload["snapshot"] = payload["candidates"][selected] if selected is not None else None
            return await self._save(conn, draft, payload, "preview" if selected is not None else "choose_candidate")

    async def select_candidate(
        self, *, telegram_id: int, draft_id: int | None, candidate_index: int, expected_revision: int | None = None
    ) -> DraftDTO:
        """Select one parsed character while checking the draft revision."""
        # Exact primitive types exclude booleans from numeric selections.

        # pylint: disable=unidiomatic-typecheck
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            conn, actor = operation.connection, operation.actor
            draft = await self._draft(conn, actor, draft_id, lock=True)
            await self._registration(conn, actor, draft)
            candidates = draft["payload"].get("candidates", [])
            if type(candidate_index) is not int or not 0 <= candidate_index < len(candidates):
                raise ApplicationValidationError(
                    copy_text("dossiers.service.DossierImportService.select_candidate.text_01")
                )
            payload = deepcopy(draft["payload"])
            payload.update(selected=candidate_index, snapshot=candidates[candidate_index])
            return await self._save(conn, draft, payload, "preview", expected_revision)

    # pylint: disable-next=too-many-arguments
    async def update_draft(
        self,
        *,
        telegram_id: int,
        draft_id: int | None,
        snapshot: WorkflowRow,
        expected_revision: int | None = None,
        expected_version: int | None = None,
    ) -> DraftDTO:
        """Replace the editable snapshot using its versioned dossier contract."""
        try:
            canonical = DossierSnapshot.from_dict(snapshot).to_dict()
        except ValueError as exc:
            raise ApplicationValidationError(str(exc)) from exc
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            conn, actor = operation.connection, operation.actor
            draft = await self._draft(conn, actor, draft_id, lock=True)
            registration = await self._registration(conn, actor, draft)
            payload = deepcopy(draft["payload"])
            payload["snapshot"] = bind_registration_links(canonical, registration)
            return await self._save(
                conn,
                draft,
                payload,
                "preview",
                expected_revision if expected_revision is not None else expected_version,
            )

    @staticmethod
    def _preview(draft: WorkflowRow) -> ImportPreview:
        """Project current validation and selected-source warnings without changing the draft."""
        payload = draft["payload"]
        if payload.get("snapshot") is None:
            return ImportPreview(
                None,
                (ImportIssue("choose_candidate", "profile", "Выберите персонажа или заполните анкету.", True),),
                False,
            )
        snapshot = DossierSnapshot.from_dict(payload["snapshot"])
        issues = list(validate_snapshot(snapshot, for_approval=False))
        if not snapshot.profile.get("name"):
            issues.append(
                ImportIssue(
                    "required_field",
                    "profile.name",
                    copy_text("dossiers.service.DossierImportService._preview.text_01"),
                    True,
                )
            )
        submission_checks = {(issue.code, issue.path) for issue in issues}
        approval_checks = validate_snapshot(snapshot, for_approval=True)
        issues.extend(
            ImportIssue(issue.code, issue.path, issue.message)
            for issue in approval_checks
            if (issue.code, issue.path) not in submission_checks
        )
        issues.extend(_source_warnings(payload, approval_checks))
        if snapshot.unrecognized_blocks:
            issues.append(
                ImportIssue(
                    "unrecognized_text",
                    "unrecognized_blocks",
                    copy_text("dossiers.service.DossierImportService._preview.text_02"),
                )
            )
        if not payload.get("source_ids"):
            issues.append(
                ImportIssue(
                    "source_required",
                    "source_ids",
                    copy_text("dossiers.service.DossierImportService._preview.text_03"),
                    True,
                )
            )
        unique = {}
        for issue in issues:
            unique.setdefault((issue.code, issue.path, issue.message), issue)
        return ImportPreview(snapshot.to_dict(), tuple(unique.values()), not any(issue.blocking for issue in issues))

    async def validate_draft(self, *, telegram_id: int, draft_id: int | None) -> ImportPreview:
        """Return blocking validation issues without submitting the draft."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            return self._preview(await self._draft(operation.connection, operation.actor, draft_id))

    async def preview_import(self, *, telegram_id: int, draft_id: int | None) -> ImportPreview:
        """Show the final user-confirmable import snapshot and issues."""
        return await self.validate_draft(telegram_id=telegram_id, draft_id=draft_id)

    # pylint: disable-next=too-many-arguments,too-many-locals
    async def submit_import(
        self,
        *,
        telegram_id: int,
        draft_id: int | None,
        submission_key: str | None = None,
        expected_revision: int | None = None,
        recipient_user_ids: list[int] | None = None,
    ) -> RequestDTO:
        """Freeze the owned draft and its sources as one idempotent request."""
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            conn, actor = operation.connection, operation.actor
            if submission_key is not None:
                retry = await find_submission_retry(conn, actor, submission_key, "character_profile")
                if retry:
                    return retry
            draft = await self._draft(conn, actor, draft_id, lock=True, allow_closed=True)
            draft_id = draft["draft_id"]
            key = submission_key or f"dossier:{draft_id}"
            retry = await find_submission_retry(conn, actor, key, "character_profile")
            if retry:
                return retry
            if expected_revision is not None and expected_revision != draft["revision"]:
                raise ConflictError(copy_text("state.load_draft.text_02"))
            if draft["is_closed"]:
                raise ConflictError(copy_text("dossiers.service.DossierImportService.submit_import.text_02"))
            await self._available(conn, actor)
            registration = await self._registration(conn, actor, draft)
            preview = self._preview(draft)
            if not preview.can_submit:
                raise ApplicationValidationError("\n".join(issue.message for issue in preview.issues if issue.blocking))
            village = None
            reference = preview.snapshot["profile"]["village"]
            if reference:
                matches = await lookup(conn, "village", reference)
                if len(matches) == 1:
                    village = matches[0]["village_id"]
            clan = None
            clan_reference = preview.snapshot["profile"]["clan"]
            if clan_reference:
                matches = await lookup(conn, "clan", clan_reference)
                if len(matches) == 1:
                    clan = matches[0]["clan_id"]
            if village != registration.village_id:
                require_registration_references(registration, village_id=village, clan_id=clan)
            if clan_reference and clan is None:
                raise ApplicationValidationError(
                    copy_text("registration.access.validate_registration_decision.text_06")
                )
            await require_existing_clan(conn, clan)
            snapshot = bind_registration_links(preview.snapshot, registration)
            request_id = await add(
                conn,
                Request,
                request_type="character_profile",
                submitter_user_id=actor.user_id,
                subject_village_id=village,
                submission_key=key,
            )
            await add(
                conn,
                DossierImport,
                request_id=request_id,
                registration_request_id=registration.request_id,
                schema_version=preview.snapshot["schema_version"],
                snapshot=snapshot,
            )
            for source_id in draft["payload"]["source_ids"]:
                source = await one(
                    conn,
                    DossierSource,
                    DossierSource.source_id == source_id,
                    DossierSource.owner_user_id == actor.user_id,
                )
                if source is None:
                    raise ApplicationValidationError(
                        copy_text("dossiers.service.DossierImportService.parse_source.text_03")
                    )
                await conn.execute(sa.insert(DossierImportSource).values(request_id=request_id, source_id=source_id))
            await conn.execute(
                sa.update(WorkflowDraft)
                .where(WorkflowDraft.draft_id == draft_id)
                .values(is_closed=True, step="submitted", updated_at=utcnow())
            )
            await notify_reviewers(conn, request_id, village, recipient_user_ids)
            return await load_request_view(conn, await load_request_context(conn, actor, request_id), viewer=actor)

    async def discard_draft(
        self, *, telegram_id: int, draft_id: int | None, expected_revision: int | None = None
    ) -> None:
        """Close an owned draft without deleting its preserved source documents."""
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            draft = await self._draft(operation.connection, operation.actor, draft_id, lock=True)
            draft_id = draft["draft_id"]
            if expected_revision is not None and expected_revision != draft["revision"]:
                raise ConflictError(copy_text("state.load_draft.text_02"))
            await operation.connection.execute(
                sa.update(WorkflowDraft)
                .where(WorkflowDraft.draft_id == draft_id)
                .values(is_closed=True, step="discarded", updated_at=utcnow())
            )
