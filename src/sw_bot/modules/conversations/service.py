"""Persist the bot's current form without putting game rules in handlers."""

from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import insert, select, update

from sw_bot.application.errors import ConflictError
from sw_bot.application.operations import OperationFactory
from sw_bot.database.models import WorkflowDraft
from sw_bot.messages import text as copy_text


@dataclass(frozen=True)
class Conversation:
    """Represent a user's open form and the revision required to update it safely."""

    draft_id: int
    step: str
    payload: dict
    revision: int


_CHARACTER_KINDS = {"proposal": "p", "post": "o", "profile": "f", "status": "s", "adjust": "a", "target": "t"}


def character_form_kind(step, payload):
    """Identify forms that can be parked when the user opens another task."""
    character_id = payload.get("character_id")
    mode = payload.get("mode") or ("post" if step.startswith("post_") else None)
    is_numeric_id = isinstance(character_id, int) and not isinstance(character_id, bool)
    if is_numeric_id and mode in _CHARACTER_KINDS:
        return f"telegram:{_CHARACTER_KINDS[mode]}:{character_id}"
    return None


def character_form_has_work(payload):
    """A menu opened without any proposed content is not a draft."""
    return any(
        payload.get(key)
        for key in ("effects", "changes", "batch_text", "target_text", "url", "basis_post_id", "basis_url")
    )


async def consume_telegram_draft(connection, owner_user_id, draft):
    """Close the exact confirmed draft in the surrounding submission transaction."""
    draft_id, revision = draft
    result = await connection.execute(
        update(WorkflowDraft)
        .where(
            WorkflowDraft.draft_id == draft_id,
            WorkflowDraft.owner_user_id == owner_user_id,
            WorkflowDraft.draft_kind == "telegram",
            WorkflowDraft.revision == revision,
            WorkflowDraft.is_closed.is_(False),
        )
        .values(is_closed=True, updated_at=datetime.now(timezone.utc))
        .returning(WorkflowDraft.draft_id)
    )
    if result.scalar_one_or_none() is None:
        raise ConflictError(copy_text("dialog.DossierEditor.answer.text_01"))


class ConversationService:
    """Persist one open Telegram form per account, including state across restarts."""

    def __init__(self, operations: OperationFactory, *, draft_kind: str = "telegram"):
        """Bind conversation reads and writes to authenticated database operations."""
        self._operations = operations
        self.draft_kind = draft_kind

    def for_web_admin(self):
        """Keep browser forms separate from the account's bot conversation."""
        return ConversationService(self._operations, draft_kind="web_admin")

    async def _current(self, connection, user_id, *, lock=False, kind=None):
        """Load the account's active draft for this surface."""
        query = select(WorkflowDraft).where(
            WorkflowDraft.owner_user_id == user_id,
            WorkflowDraft.draft_kind == (kind or self.draft_kind),
            WorkflowDraft.is_closed.is_(False),
        )
        if lock:
            query = query.with_for_update()
        return (await connection.execute(query)).mappings().one_or_none()

    @staticmethod
    def _view(row):
        """Project a database draft onto the application-facing conversation fields."""
        return Conversation(row["draft_id"], row["step"], row["payload"], row["revision"])

    async def get(self, *, telegram_id: int) -> Conversation | None:
        """Return the account's open conversation, if any."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            row = await self._current(operation.connection, operation.actor.user_id)
            return self._view(row) if row else None

    async def get_character_draft(self, *, telegram_id: int, character_id: int, mode: str) -> Conversation | None:
        """Return an active or saved character form containing entered work."""
        kind = character_form_kind("", {"character_id": character_id, "mode": mode})
        if self.draft_kind != "telegram" or kind is None:
            return None
        async with self._operations.by_telegram_id(telegram_id) as operation:
            connection, user_id = operation.connection, operation.actor.user_id
            row = await self._current(connection, user_id)
            if row and character_form_kind(row["step"], row["payload"]) == kind:
                return self._view(row) if character_form_has_work(row["payload"]) else None
            saved = await self._current(connection, user_id, kind=kind)
            if saved:
                return self._view(saved)
            legacy = row["payload"].get("_suspended_proposal") if row else None
            if legacy and character_form_kind("change_idle", legacy) == kind and character_form_has_work(legacy):
                return Conversation(row["draft_id"], "change_idle", legacy, row["revision"])
            return None

    @staticmethod
    async def _close(connection, draft_id):
        """Mark a conversation draft closed inside the current transaction."""
        await connection.execute(
            update(WorkflowDraft)
            .where(WorkflowDraft.draft_id == draft_id)
            .values(is_closed=True, updated_at=datetime.now(timezone.utc))
        )

    async def _park(self, connection, user_id, kind, step, payload):
        """Save work from the current character form so the user can resume it later."""
        if kind is None or not character_form_has_work(payload):
            return
        existing = await self._current(connection, user_id, kind=kind)
        payload = {key: value for key, value in payload.items() if key not in {"_review_queue", "_suspended_proposal"}}
        if existing:
            await connection.execute(
                update(WorkflowDraft)
                .where(WorkflowDraft.draft_id == existing["draft_id"])
                .values(
                    step=step, payload=payload, revision=existing["revision"] + 1, updated_at=datetime.now(timezone.utc)
                )
            )
        else:
            await connection.execute(
                insert(WorkflowDraft).values(owner_user_id=user_id, draft_kind=kind, step=step, payload=payload)
            )

    async def _retain_legacy_proposal(self, connection, user_id, row):
        """Recover a proposal stored inside an older conversation payload before closing it."""
        saved = row["payload"].get("_suspended_proposal")
        if not saved:
            return
        kind = character_form_kind("change_idle", saved)
        if kind and not await self._current(connection, user_id, kind=kind):
            await self._park(connection, user_id, kind, "change_idle", saved)

    async def pause(self, *, telegram_id: int, previous: Conversation) -> None:
        """Save work and close the active prompt only if it is still the one being left."""
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            connection, user_id = operation.connection, operation.actor.user_id
            row = await self._current(connection, user_id, lock=True)
            if row is None or (row["draft_id"], row["revision"]) != (previous.draft_id, previous.revision):
                raise ConflictError(copy_text("dialog.DossierEditor.answer.text_01"))
            if self.draft_kind == "telegram":
                await self._retain_legacy_proposal(connection, user_id, row)
                kind = character_form_kind(row["step"], row["payload"])
                await self._park(connection, user_id, kind, row["step"], row["payload"])
            await self._close(connection, row["draft_id"])

    async def set(
        self,
        *,
        telegram_id: int,
        step: str,
        payload: dict,
        expected_revision: int | None = None,
        expected_draft_id: int | None = None,
    ) -> Conversation:
        """Start or advance a conversation, rejecting updates from stale form revisions."""
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            connection, user_id = operation.connection, operation.actor.user_id
            row = await self._current(connection, user_id, lock=True)
            if expected_revision is not None and (row is None or row["revision"] != expected_revision):
                raise ConflictError(copy_text("dialog.DossierEditor.answer.text_01"))
            if expected_draft_id is not None and (row is None or row["draft_id"] != expected_draft_id):
                raise ConflictError(copy_text("dialog.DossierEditor.answer.text_01"))
            if self.draft_kind == "telegram":
                kind = character_form_kind(step, payload)
                if row:
                    await self._retain_legacy_proposal(connection, user_id, row)
                    prior_kind = character_form_kind(row["step"], row["payload"])
                    if prior_kind != kind:
                        await self._park(connection, user_id, prior_kind, row["step"], row["payload"])
                        await self._close(connection, row["draft_id"])
                        row = None
                if kind:
                    saved = await self._current(connection, user_id, kind=kind)
                    if saved:
                        await self._close(connection, saved["draft_id"])
            if row:
                statement = (
                    update(WorkflowDraft)
                    .where(WorkflowDraft.draft_id == row["draft_id"])
                    .values(
                        step=step, payload=payload, revision=row["revision"] + 1, updated_at=datetime.now(timezone.utc)
                    )
                )
            else:
                statement = insert(WorkflowDraft).values(
                    owner_user_id=user_id, draft_kind=self.draft_kind, step=step, payload=payload
                )
            result = await connection.execute(statement.returning(*WorkflowDraft.__table__.columns))
            return self._view(result.mappings().one())

    async def clear(self, *, telegram_id: int, previous: Conversation | None = None, consumed_proposal=None) -> None:
        """Close the current conversation without deleting its recorded state."""
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            connection, user_id = operation.connection, operation.actor.user_id
            row = await self._current(connection, user_id, lock=True)
            if previous is not None and (
                row is None or (row["draft_id"], row["revision"]) != (previous.draft_id, previous.revision)
            ):
                raise ConflictError(copy_text("dialog.DossierEditor.answer.text_01"))
            if row:
                if self.draft_kind == "telegram":
                    await self._retain_legacy_proposal(connection, user_id, row)
                    if consumed_proposal and previous and previous.payload.get("mode") == "post":
                        kind = character_form_kind("", {**previous.payload, "mode": "proposal"})
                        saved = await self._current(connection, user_id, kind=kind) if kind else None
                        if saved and [saved["draft_id"], saved["revision"]] == consumed_proposal:
                            await self._close(connection, saved["draft_id"])
                await self._close(connection, row["draft_id"])
