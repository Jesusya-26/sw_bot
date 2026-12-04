"""Manage private character models using the existing document store."""

import logging

import sqlalchemy as sa

from sw_bot.application.character_access import visible_character
from sw_bot.application.errors import ConflictError
from sw_bot.application.operations import OperationFactory
from sw_bot.application.ports.documents import MAX_MODEL_BYTES, DocumentStorageError, DocumentStore
from sw_bot.database import models as db
from sw_bot.modules.catalogs.item_names import named_candidates
from sw_bot.modules.characters import model_uploads
from sw_bot.modules.characters.glb import validate_model
from sw_bot.modules.notifications.events import MODEL_AVAILABLE, enqueue_event
from sw_bot.modules.shinobipass.access import require_membership
from sw_bot.modules.workflow.access import load_character_context
from sw_bot.modules.workflow.storage import one
from sw_bot.shared.errors.common import AccessDeniedError, EntityNotFoundById

LOG = logging.getLogger(__name__)
STALE = "Модель уже изменили. Обнови карточку персонажа."


def _summary(row):
    """Expose model status without returning an object-store key."""
    if not row:
        return None
    return {
        "file_name": row["file_name"],
        "byte_size": row["byte_size"],
        "enabled": row["enabled"],
        "revision": row["revision"],
    }


async def _admin_target(operation, character_id, *, lock=False):
    """Require administration of the character's current village."""
    return await load_character_context(operation.connection, operation.actor, character_id, admin=True, lock=lock)


async def _row(connection, character_id):
    """Load the metadata for one already authorized subject."""
    return await one(connection, db.CharacterModel, db.CharacterModel.character_id == character_id)


def _require_revision(row, revision):
    """Preserve the newer record if another manager has changed the model."""
    if _revision(row) != revision:
        raise ConflictError(STALE)


def _revision(row):
    """Return the revision used by new uploads when no model exists."""
    return row["revision"] if row else 0


async def _notify_available(connection, character):
    """Notify the owner when a model starts being visible in the active character's gallery."""
    if character["status"] == "active":
        await enqueue_event(
            connection,
            character["user_id"],
            MODEL_AVAILABLE,
            {"character_id": character["character_id"], "character": character["name"]},
        )


class CharacterModelService:
    """Gate player downloads on ownership, SHINOBIPASS, and the independent visibility flag."""

    def __init__(self, operations: OperationFactory, documents: DocumentStore):
        """Share transaction and byte storage with the rest of the application."""
        self._operations = operations
        self._documents = documents

    async def list_targets(self, *, telegram_id, query):
        """Find current characters within the administrator's management scope."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            connection, actor = operation.connection, operation.actor
            if not actor.is_superadmin and not actor.admin_village_ids:
                raise AccessDeniedError(actor.user_id, "character_model")
            character = db.Character
            statement = (
                sa.select(character.character_id, character.name, db.Village.name.label("village"))
                .outerjoin(db.Village, db.Village.village_id == character.village_id)
                .where(character.status == "active")
            )
            if not actor.is_superadmin:
                statement = statement.where(visible_character(actor), character.village_id.in_(actor.admin_village_ids))
            if query.strip():
                rows = await named_candidates(connection, statement, character.character_id, query, limit=24)
            else:
                rows = (
                    await connection.execute(statement.order_by(character.name, character.character_id).limit(24))
                ).mappings()
            return [{"id": str(row["character_id"]), "name": row["name"], "village": row["village"]} for row in rows]

    async def admin_model(self, *, telegram_id, character_id):
        """Read one manageable model, including one currently hidden from its player."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            character = await _admin_target(operation, character_id)
            return {
                "character": {"id": str(character_id), "name": character["name"]},
                "model": _summary(await _row(operation.connection, character_id)),
            }

    async def begin_upload(self, *, telegram_id, character_id, command):
        """Start a new upload or return the next part of the same file."""
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            await _admin_target(operation, character_id)
            previous = await _row(operation.connection, character_id)
            return await model_uploads.begin(
                operation.connection,
                user_id=operation.actor.user_id,
                character_id=character_id,
                command=command,
                model_revision=_revision(previous),
            )

    # pylint: disable-next=too-many-arguments
    async def upload_part(self, *, telegram_id, character_id, upload_id, index, content):
        """Record one part under the administrator's existing upload."""
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            await _admin_target(operation, character_id)
            connection, user_id = operation.connection, operation.actor.user_id
            manifest = await model_uploads.active(connection, user_id, character_id, upload_id)
            return await model_uploads.append_part(connection, manifest, index, content)

    async def finish_upload(self, *, telegram_id, character_id, upload_id):
        """Publish only a complete GLB and make a lost confirmation safe to retry."""
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            character = await _admin_target(operation, character_id, lock=True)
            connection, user_id = operation.connection, operation.actor.user_id
            manifest = await model_uploads.active(connection, user_id, character_id, upload_id)
            previous = await _row(connection, character_id)
            if manifest["completed"]:
                return _summary(previous)
            _require_revision(previous, manifest["revision"])
            content = await model_uploads.assemble(connection, manifest)
            name = validate_model(content, manifest["file_name"])
            await model_uploads.complete(connection, user_id)
            values = await self._write_model(connection, character, previous, content, name)
        if previous:
            await self._discard(previous["storage_key"])
        return _summary(values)

    # pylint: disable-next=too-many-arguments
    async def replace(self, *, telegram_id, character_id, content, filename, revision):
        """Publish a validated file atomically and keep the current visibility on replacement."""
        name = validate_model(content, filename)
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            character = await _admin_target(operation, character_id, lock=True)
            connection = operation.connection
            previous = await _row(connection, character_id)
            _require_revision(previous, revision)
            values = await self._write_model(connection, character, previous, content, name)
        if previous:
            await self._discard(previous["storage_key"])
        return _summary(values)

    # pylint: disable-next=too-many-arguments,too-many-positional-arguments
    async def _write_model(self, connection, character, previous, content, name):
        """Store bytes privately and point the authorized character at the new file."""
        stored = await self._documents.put(content, name, max_bytes=MAX_MODEL_BYTES)
        character_id = character["character_id"]
        values = {
            "storage_key": stored.storage_key,
            "sha256": stored.sha256,
            "byte_size": stored.byte_size,
            "file_name": stored.file_name,
            "enabled": previous["enabled"] if previous else True,
            "revision": _revision(previous) + 1,
        }
        try:
            if previous:
                await connection.execute(
                    sa.update(db.CharacterModel).where(db.CharacterModel.character_id == character_id).values(**values)
                )
            else:
                await connection.execute(sa.insert(db.CharacterModel).values(character_id=character_id, **values))
                await _notify_available(connection, character)
        except Exception:
            await self._discard(stored.storage_key)
            raise
        return values

    async def set_visibility(self, *, telegram_id, character_id, enabled, revision):
        """Hide or show an existing file without uploading it again."""
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            character = await _admin_target(operation, character_id, lock=True)
            connection = operation.connection
            current = await _row(connection, character_id)
            if not current:
                raise EntityNotFoundById(character_id, "character_model")
            _require_revision(current, revision)
            if current["enabled"] == enabled:
                return _summary(current)
            values = {"enabled": enabled, "revision": revision + 1}
            await connection.execute(
                sa.update(db.CharacterModel).where(db.CharacterModel.character_id == character_id).values(**values)
            )
            if enabled:
                await _notify_available(connection, character)
            return _summary({**current, **values})

    async def player_model(self, *, telegram_id, character_id=None):
        """Return model metadata for the active owner's cabinet when enabled."""
        row = await self._player_row(telegram_id, character_id)
        return {**_summary(row), "character_id": str(row["character_id"])} if row else None

    async def player_content(self, *, telegram_id, character_id, revision):
        """Recheck visibility, membership, and the current model after the external read."""
        row = await self._player_row(telegram_id, character_id)
        if not row or row["revision"] != revision:
            raise EntityNotFoundById(revision, "character_model")
        data = await self._documents.read(row["storage_key"], expected_sha256=row["sha256"], max_bytes=row["byte_size"])
        current = await self._player_row(telegram_id, character_id)
        if not current or current["revision"] != revision:
            raise EntityNotFoundById(revision, "character_model")
        return data

    async def admin_content(self, *, telegram_id, character_id, revision):
        """Preview a saved file only while the administrator retains access to the subject."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            await _admin_target(operation, character_id)
            row = await _row(operation.connection, character_id)
            if not row:
                raise EntityNotFoundById(character_id, "character_model")
            _require_revision(row, revision)
        data = await self._documents.read(row["storage_key"], expected_sha256=row["sha256"], max_bytes=row["byte_size"])
        current = await self.admin_model(telegram_id=telegram_id, character_id=character_id)
        _require_revision(current["model"], revision)
        return data

    async def _player_row(self, telegram_id, character_id=None):
        """Resolve the model through active ownership, even when the caller is an administrator."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            connection, actor = operation.connection, operation.actor
            await require_membership(connection, actor.user_id)
            statement = (
                sa.select(db.CharacterModel)
                .join(db.Character, db.Character.character_id == db.CharacterModel.character_id)
                .where(
                    db.Character.user_id == actor.user_id,
                    db.Character.status == "active",
                    db.CharacterModel.enabled.is_(True),
                )
            )
            if character_id is not None:
                statement = statement.where(db.CharacterModel.character_id == character_id)
            return (await connection.execute(statement)).mappings().one_or_none()

    async def _discard(self, storage_key):
        """Remove an unreferenced object without invalidating a successful replacement."""
        try:
            await self._documents.delete(storage_key)
        except DocumentStorageError:
            LOG.warning("Could not remove an unreferenced character model")
