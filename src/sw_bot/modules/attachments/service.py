"""Authorize attachment metadata and coordinate durable reservations with private immutable storage."""

import asyncio
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.sql.functions import count as sql_count

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.application.operations import OperationFactory
from sw_bot.application.ports.documents import (
    DocumentIntegrityError,
    DocumentNotFoundError,
    DocumentStorageError,
    DocumentStore,
)
from sw_bot.database import models as db
from sw_bot.messages import text as copy_text
from sw_bot.modules.attachments.access import require_target, row_target, target_predicate
from sw_bot.modules.attachments.contracts import AttachmentDownload, AttachmentPage, AttachmentView
from sw_bot.modules.attachments.storage import (
    choose_fallback_main,
    get_row,
    lock_target,
    main_id,
    project,
    require_capacity,
)
from sw_bot.modules.attachments.validation import validate_upload
from sw_bot.modules.shinobipass.access import membership_status
from sw_bot.shared.errors import BackendError
from sw_bot.shared.errors.common import EntityNotFoundById

# Commands include the authenticated actor and target rather than accepting privilege flags.
# pylint: disable=too-many-arguments


class AttachmentService:
    """Commit a reservation before PUT and a tombstone before DELETE; retain keys across all retries."""

    def __init__(self, operations: OperationFactory, store: DocumentStore):
        """Bind metadata transactions and the external byte store independently."""
        self._operations = operations
        self._store = store

    async def list_for_target(
        self, *, telegram_id: int, target_kind: str, target_id: int, kind: str = "all", cursor: int = 0, limit: int = 8
    ) -> AttachmentPage:
        """Read a bounded page of ready attachments after checking current target access."""
        if kind not in {"all", "image", "file"}:
            raise ApplicationValidationError(copy_text("attachments.service.AttachmentService.list_for_target.text_01"))
        cursor, limit = max(0, cursor), min(8, max(1, limit))
        async with self._operations.by_telegram_id(telegram_id) as operation:
            access = await require_target(operation, target_kind, target_id)
            query = sa.select(db.Attachment).where(
                target_predicate(target_kind, target_id), db.Attachment.state == "ready"
            )
            if kind != "all":
                query = query.where(db.Attachment.is_image.is_(kind == "image"))
            rows = list(
                (
                    await operation.connection.execute(
                        query.order_by(db.Attachment.attachment_id).offset(cursor).limit(limit + 1)
                    )
                ).mappings()
            )
            has_more = len(rows) > limit
            pending = (
                await operation.connection.execute(
                    sa.select(sql_count())
                    .select_from(db.Attachment)
                    .where(
                        target_predicate(target_kind, target_id),
                        db.Attachment.state == "pending",
                        db.Attachment.actor_user_id == operation.actor.user_id,
                    )
                )
            ).scalar_one()
            return AttachmentPage(
                items=tuple(project(row, can_manage=access.can_manage) for row in rows[:limit]),
                has_more=has_more,
                next_cursor=cursor + limit if has_more else None,
                can_manage=access.can_manage,
                main_attachment_id=await main_id(operation.connection, target_kind, target_id),
                target_name=access.name,
                village_id=access.village_id,
                pending_count=pending if access.can_manage else 0,
            )

    async def _authorized_row(self, operation, attachment_id, *, write=False, lock=False, deleted=False):
        """Check access using the actual target and optionally lock it before locking the attachment."""
        row = await get_row(operation.connection, attachment_id)
        access = await require_target(operation, *row_target(row), write=write, lock=lock)
        if lock:
            row = await get_row(operation.connection, attachment_id, lock=True)
        if row["state"] != "ready" and not (deleted and row["state"] in {"deleted", "pending"}):
            raise EntityNotFoundById(attachment_id, "attachment")
        return row, access

    async def get(self, *, telegram_id: int, attachment_id: int) -> AttachmentView:
        """Return current metadata for a ready attachment visible to the authenticated actor."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            row, access = await self._authorized_row(operation, attachment_id)
            return project(row, can_manage=access.can_manage)

    async def download(self, *, telegram_id: int, attachment_id: int) -> AttachmentDownload:
        """Verify stored bytes and recheck access after the external read before returning them."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            row, _access = await self._authorized_row(operation, attachment_id)
        try:
            content = await self._store.read(row["storage_key"], expected_sha256=row["sha256"])
        except DocumentNotFoundError:
            raise DocumentStorageError(copy_text("attachments.service.AttachmentService.download.text_01")) from None
        except DocumentIntegrityError:
            raise DocumentStorageError(copy_text("attachments.service.AttachmentService.download.text_02")) from None
        # Access and deletion can change during external I/O, so check again before returning bytes.
        return AttachmentDownload(await self.get(telegram_id=telegram_id, attachment_id=attachment_id), content)

    async def get_main(self, *, telegram_id: int, character_id: int) -> AttachmentDownload | None:
        """Download the current main image of a visible character when one has been selected."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            await require_target(operation, "character", character_id)
            attachment_id = await main_id(operation.connection, "character", character_id)
        return await self.download(telegram_id=telegram_id, attachment_id=attachment_id) if attachment_id else None

    async def _reserve(self, telegram_id, target_kind, target_id, *, metadata, submission_key):
        """Reserve space and a stable object key for this upload, reusing an identical prior submission."""
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            existing = (
                (
                    await operation.connection.execute(
                        sa.select(db.Attachment).where(
                            db.Attachment.actor_user_id == operation.actor.user_id,
                            db.Attachment.submission_key == submission_key,
                        )
                    )
                )
                .mappings()
                .one_or_none()
            )
            if existing is not None and (
                row_target(existing) != (target_kind, target_id)
                or any(existing[key] != value for key, value in metadata.items())
            ):
                raise ConflictError(copy_text("attachments.service.AttachmentService._reserve.text_01"))
            await require_target(operation, target_kind, target_id, write=True, lock=True)
            if existing is not None:
                if existing["state"] == "deleted":
                    raise ConflictError(copy_text("attachments.service.AttachmentService._reserve.text_02"))
                return dict(existing)
            await self._require_subscription_capacity(operation, target_kind, target_id, is_image=metadata["is_image"])
            await require_capacity(operation.connection, target_kind, target_id, is_image=metadata["is_image"])
            values = {
                **metadata,
                "actor_user_id": operation.actor.user_id,
                "submission_key": submission_key,
                "storage_key": uuid4().hex,
                {"character": "character_id", "building": "village_building_id", "mission": "mission_id"}[
                    target_kind
                ]: target_id,
            }
            row = (
                (
                    await operation.connection.execute(
                        sa.insert(db.Attachment).values(**values).returning(*db.Attachment.__table__.c)
                    )
                )
                .mappings()
                .one()
            )
            return dict(row)

    @staticmethod
    async def _require_subscription_capacity(operation, target_kind, target_id, *, is_image, attachment_id=None):
        """Reserve the one free preview under the existing actor and target locks."""
        if (
            target_kind != "character"
            or (await membership_status(operation.connection, operation.actor.user_id)).active
        ):
            return
        query = (
            sa.select(sql_count())
            .select_from(db.Attachment)
            .where(db.Attachment.character_id == target_id, db.Attachment.state.in_(("ready", "pending")))
        )
        if attachment_id is not None:
            query = query.where(db.Attachment.attachment_id != attachment_id)
        count = (await operation.connection.execute(query)).scalar_one()
        if not is_image or count:
            raise ApplicationValidationError(copy_text("shinobipass.upload_required"))

    async def cancel_pending(self, *, telegram_id: int, target_kind: str, target_id: int) -> int:
        """Let an uploader cancel hidden reservations after an error or a lost conversation."""
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            await require_target(operation, target_kind, target_id, write=True, lock=True)
            rows = (
                (
                    await operation.connection.execute(
                        sa.select(db.Attachment.__table__)
                        .where(
                            target_predicate(target_kind, target_id),
                            db.Attachment.state == "pending",
                            db.Attachment.actor_user_id == operation.actor.user_id,
                        )
                        .order_by(db.Attachment.attachment_id)
                        .with_for_update()
                    )
                )
                .mappings()
                .all()
            )
            if rows:
                await operation.connection.execute(
                    sa.update(db.Attachment)
                    .where(db.Attachment.attachment_id.in_([row["attachment_id"] for row in rows]))
                    .values(state="deleted", is_main=False, deleted_at=datetime.now(timezone.utc))
                )
        for row in rows:
            await self._purge(row)
        return len(rows)

    async def upload(
        self, *, telegram_id: int, target_kind: str, target_id: int, content: bytes, filename: str, submission_key: str
    ) -> AttachmentView:
        """Validate an upload, reserve its metadata, store its bytes, then make the file visible."""
        metadata = await asyncio.to_thread(validate_upload, content, filename, submission_key)
        row = await self._reserve(telegram_id, target_kind, target_id, metadata=metadata, submission_key=submission_key)
        if row["state"] == "ready":
            return await self.get(telegram_id=telegram_id, attachment_id=row["attachment_id"])
        await self._store.put(content, row["file_name"], storage_key=row["storage_key"])
        try:
            return await self._finalize(telegram_id, target_kind, target_id, row["attachment_id"])
        except BackendError:
            abandoned = await self._abandon_pending(row)
            if abandoned is not None:
                await self._purge(abandoned)
            raise

    async def _finalize(self, telegram_id, target_kind, target_id, attachment_id):
        """Promote a stored upload to ready and select a fallback portrait while holding the target lock."""
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            access = await require_target(operation, target_kind, target_id, write=True, lock=True)
            current = await get_row(operation.connection, attachment_id, lock=True)
            if current["state"] == "deleted":
                raise ConflictError(copy_text("attachments.service.AttachmentService._reserve.text_02"))
            if current["state"] == "pending":
                await self._require_subscription_capacity(
                    operation, target_kind, target_id, is_image=current["is_image"], attachment_id=attachment_id
                )
                await operation.connection.execute(
                    sa.update(db.Attachment).where(db.Attachment.attachment_id == attachment_id).values(state="ready")
                )
                if target_kind == "character" and current["is_image"]:
                    await choose_fallback_main(operation.connection, target_id)
            current = await get_row(operation.connection, attachment_id)
            result = project(current, can_manage=access.can_manage)
        return result

    async def _abandon_pending(self, row, *, before=None):
        """A failed finalizer may discard only its pending reservation, never a concurrently ready upload."""
        async with self._operations.connection_manager.transaction() as connection:
            await lock_target(connection, row)
            current = await get_row(connection, row["attachment_id"], lock=True)
            if current["state"] == "ready":
                return None
            if current["state"] == "pending":
                if before is not None:
                    created = current["created_at"]
                    if created.tzinfo is None:
                        created = created.replace(tzinfo=timezone.utc)
                    if created >= before:
                        return None
                await connection.execute(
                    sa.update(db.Attachment)
                    .where(db.Attachment.attachment_id == row["attachment_id"])
                    .values(state="deleted", is_main=False, deleted_at=datetime.now(timezone.utc))
                )
            return current

    async def set_main(self, *, telegram_id: int, attachment_id: int) -> AttachmentView:
        """Select a character's ready image as its portrait, clearing the previous selection."""
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            row, access = await self._authorized_row(operation, attachment_id, write=True, lock=True)
            if row["character_id"] is None or not row["is_image"]:
                raise ApplicationValidationError(copy_text("attachments.service.AttachmentService.set_main.text_01"))
            await operation.connection.execute(
                sa.update(db.Attachment)
                .where(db.Attachment.character_id == row["character_id"], db.Attachment.is_main.is_(True))
                .values(is_main=False)
            )
            await operation.connection.execute(
                sa.update(db.Attachment).where(db.Attachment.attachment_id == attachment_id).values(is_main=True)
            )
            return project(await get_row(operation.connection, attachment_id), can_manage=access.can_manage)

    async def delete(self, *, telegram_id: int, attachment_id: int) -> None:
        """Hide an attachment immediately and then try to remove its stored object."""
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            row, _access = await self._authorized_row(operation, attachment_id, write=True, lock=True, deleted=True)
            if row["state"] != "deleted":
                await operation.connection.execute(
                    sa.update(db.Attachment)
                    .where(db.Attachment.attachment_id == attachment_id)
                    .values(state="deleted", is_main=False, deleted_at=datetime.now(timezone.utc))
                )
                if row["character_id"] is not None:
                    await choose_fallback_main(operation.connection, row["character_id"])
        await self._purge(row)

    async def _purge(self, row):
        """Attempt object deletion and record the attempt on the retained metadata row."""
        try:
            await self._store.delete(row["storage_key"])
            success = True
        except DocumentStorageError:
            success = False
        async with self._operations.connection_manager.transaction() as connection:
            await connection.execute(
                sa.update(db.Attachment)
                .where(db.Attachment.attachment_id == row["attachment_id"], db.Attachment.state == "deleted")
                .values(cleanup_checked_at=datetime.now(timezone.utc))
            )
        return success

    async def cleanup_deleted(self, *, limit: int = 20) -> int:
        """Expire day-old reservations and retry retained tombstones without holding DB locks during I/O."""
        limit = min(100, max(1, limit))
        expiry = datetime.now(timezone.utc) - timedelta(days=1)
        async with self._operations.connection_manager.transaction() as connection:
            pending = list(
                (
                    await connection.execute(
                        sa.select(db.Attachment)
                        .where(db.Attachment.state == "pending", db.Attachment.created_at < expiry)
                        .order_by(db.Attachment.created_at, db.Attachment.attachment_id)
                        .limit(limit)
                    )
                ).mappings()
            )
        for row in pending:
            await self._abandon_pending(row, before=expiry)
        async with self._operations.connection_manager.transaction() as connection:
            rows = list(
                (
                    await connection.execute(
                        sa.select(db.Attachment)
                        .where(db.Attachment.state == "deleted")
                        .order_by(db.Attachment.cleanup_checked_at.asc().nulls_first(), db.Attachment.attachment_id)
                        .limit(limit)
                    )
                ).mappings()
            )
        count = 0
        for row in rows:
            count += await self._purge(row)
        return count
