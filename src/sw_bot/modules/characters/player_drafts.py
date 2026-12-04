"""Store a member's active profile draft alongside the existing workflow drafts."""

import sqlalchemy as sa

from sw_bot.application.errors import CharacterNotFoundError, ConflictError
from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.messages import text as copy_text
from sw_bot.modules.shinobipass.access import require_membership, utcnow
from sw_bot.modules.workflow.storage import one

KIND = "web_player_profile"


class PlayerProfileDraftService:
    """Keep a separate versioned draft for the member's active character."""

    def __init__(self, operations: OperationFactory):
        """Use actor-scoped operations for transactional access to player drafts."""
        self._operations = operations

    async def get(self, *, telegram_id):
        """Resume only a draft belonging to the currently active character."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            connection, actor = operation.connection, operation.actor
            await require_membership(connection, actor.user_id)
            row = await self._current(connection, actor.user_id)
            character_id = await self._character_id(connection, actor.user_id)
            return self._view(row) if row and self._belongs_to(row, character_id) else None

    async def save(self, *, telegram_id, draft, expected):
        """Save one revision or replace a draft for a character that is no longer active."""
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            connection, actor = operation.connection, operation.actor
            await require_membership(connection, actor.user_id)
            character_id = await self._character_id(connection, actor.user_id)
            if character_id is None or draft["character_id"] != str(character_id):
                raise CharacterNotFoundError(int(draft["character_id"]))
            row = await self._current(connection, actor.user_id, lock=True)
            if expected is not None:
                self._require_revision(row, expected)
            elif row and self._belongs_to(row, character_id):
                raise ConflictError(copy_text("shinobipass.player.draft_conflict"))
            if row:
                statement = (
                    sa.update(db.WorkflowDraft)
                    .where(db.WorkflowDraft.draft_id == row["draft_id"])
                    .values(payload=draft, revision=row["revision"] + 1, updated_at=utcnow())
                )
            else:
                statement = sa.insert(db.WorkflowDraft).values(
                    owner_user_id=actor.user_id, draft_kind=KIND, step="profile", payload=draft
                )
            result = await connection.execute(statement.returning(db.WorkflowDraft.__table__))
            return self._view(result.mappings().one())

    async def discard(self, *, telegram_id, expected):
        """Close only the exact saved draft, preserving work from another tab."""
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            connection, actor = operation.connection, operation.actor
            await require_membership(connection, actor.user_id)
            row = await self._current(connection, actor.user_id, lock=True)
            if row is None:
                return
            self._require_revision(row, expected)
            await connection.execute(
                sa.update(db.WorkflowDraft)
                .where(db.WorkflowDraft.draft_id == row["draft_id"])
                .values(is_closed=True, updated_at=utcnow())
            )

    @staticmethod
    async def _current(connection, user_id, *, lock=False):
        """Find the user's open player draft and optionally lock it for an update."""
        return await one(
            connection,
            db.WorkflowDraft,
            db.WorkflowDraft.owner_user_id == user_id,
            db.WorkflowDraft.draft_kind == KIND,
            db.WorkflowDraft.is_closed.is_(False),
            lock=lock,
        )

    @staticmethod
    async def _character_id(connection, user_id):
        """Find the user's currently active character for the draft ownership check."""
        result = await connection.execute(
            sa.select(db.Character.character_id).where(
                db.Character.user_id == user_id,
                db.Character.status == "active",
            )
        )
        return result.scalar_one_or_none()

    @staticmethod
    def _belongs_to(row, character_id):
        """Check whether a saved draft belongs to the currently active character."""
        return character_id is not None and row["payload"]["character_id"] == str(character_id)

    @staticmethod
    def _require_revision(row, expected):
        """Reject a stale write unless both draft ID and revision match the stored row."""
        if row is None or (str(row["draft_id"]), row["revision"]) != expected:
            raise ConflictError(copy_text("shinobipass.player.draft_conflict"))

    @staticmethod
    def _view(row):
        """Return the saved form data with its concurrency token for the client."""
        return {**row["payload"], "id": str(row["draft_id"]), "revision": row["revision"]}
