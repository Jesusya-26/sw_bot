"""Track acknowledged chunks for an administrator's current model upload."""

from dataclasses import dataclass
from datetime import timedelta
from io import BytesIO

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.application.ports.documents import MAX_MODEL_BYTES
from sw_bot.database.models import CharacterModelUpload as Upload
from sw_bot.database.models import CharacterModelUploadPart as Part
from sw_bot.modules.characters.glb import model_filename
from sw_bot.modules.workflow.storage import one, utcnow

PART_BYTES = 1024**2
UPLOAD_LIFETIME = timedelta(hours=24)
UPLOAD_ENDED = "Эта загрузка завершилась или устарела. Выбери файл заново."


@dataclass(frozen=True)
class ModelUpload:
    """Bind one client retry key to the original file and model revision."""

    upload_id: str
    filename: str
    byte_size: int
    revision: int


def _part_count(size):
    """Count complete or final partial chunks in one model."""
    return (size + PART_BYTES - 1) // PART_BYTES


def _progress(upload):
    """Return the next byte range to send, or all parts acknowledged."""
    return {"next_part": upload["next_part"], "part_bytes": PART_BYTES}


async def _delete_staged(connection, *conditions, skip_locked=False):
    """Release staged bytes before discarding their manifest."""
    query = sa.select(Upload.user_id).where(*conditions).with_for_update(skip_locked=skip_locked)
    owners = (await connection.execute(query)).scalars().all()
    if owners:
        await connection.execute(sa.delete(Part).where(Part.user_id.in_(owners)))
        await connection.execute(sa.delete(Upload).where(Upload.user_id.in_(owners)))


async def begin(connection, *, user_id, character_id, command, model_revision):
    """Create a manifest or resume the same file from its next missing part."""
    name = model_filename(command.filename)
    if not 0 < command.byte_size <= MAX_MODEL_BYTES:
        raise ApplicationValidationError("Размер файла превышает допустимый предел.")
    now = utcnow()
    await _delete_staged(connection, Upload.updated_at < now - UPLOAD_LIFETIME, skip_locked=True)
    target = Upload.user_id == user_id
    current = await one(connection, Upload, target)
    values = {
        "character_id": character_id,
        "upload_id": command.upload_id,
        "file_name": name,
        "byte_size": command.byte_size,
        "revision": command.revision,
    }
    if current and current["upload_id"] == command.upload_id:
        if any(current[key] != value for key, value in values.items()):
            raise ConflictError("Выбран другой файл. Начни новую загрузку.")
        await connection.execute(sa.update(Upload).where(target).values(updated_at=now))
        return _progress(current)
    if command.revision != model_revision:
        raise ConflictError("Модель уже изменили. Обнови карточку персонажа.")
    if current:
        await _delete_staged(connection, target)
    await connection.execute(
        sa.insert(Upload).values(
            **values,
            user_id=user_id,
            next_part=0,
            completed=False,
            updated_at=now,
        )
    )
    return _progress({"next_part": 0})


async def active(connection, user_id, character_id, upload_id):
    """Resolve a still-valid upload belonging to the current administrator."""
    manifest = await one(
        connection,
        Upload,
        Upload.user_id == user_id,
        Upload.character_id == character_id,
        Upload.upload_id == upload_id,
        Upload.updated_at >= utcnow() - UPLOAD_LIFETIME,
        lock=True,
    )
    if not manifest:
        raise ConflictError(UPLOAD_ENDED)
    return manifest


async def append_part(connection, manifest, index, content):
    """Persist the expected part once, accepting a retry with identical bytes."""
    if manifest["completed"]:
        raise ConflictError(UPLOAD_ENDED)
    size = manifest["byte_size"]
    next_part = manifest["next_part"]
    if not 0 <= index < _part_count(size) or len(content) != min(PART_BYTES, size - index * PART_BYTES):
        raise ApplicationValidationError("Получена неполная или недопустимая часть файла.")
    if index > next_part:
        raise ConflictError("Пропущена часть файла. Продолжи загрузку с сохранённого места.")
    user_id = manifest["user_id"]
    if index < next_part:
        previous = await one(connection, Part, Part.user_id == user_id, Part.part_index == index)
        if previous is None or previous["content"] != content:
            raise ConflictError("Содержимое файла изменилось. Выбери файл заново.")
    else:
        await connection.execute(sa.insert(Part).values(user_id=user_id, part_index=index, content=content))
        next_part += 1
    await connection.execute(
        sa.update(Upload)
        .where(Upload.user_id == user_id)
        .values(
            next_part=next_part,
            updated_at=utcnow(),
        )
    )
    return _progress({"next_part": next_part})


async def assemble(connection, manifest):
    """Assemble a complete upload with bounded batches of staged parts."""
    size = manifest["byte_size"]
    count = _part_count(size)
    if manifest["next_part"] != count:
        raise ConflictError("Файл передан не полностью. Продолжи загрузку.")
    data = BytesIO()
    for start in range(0, count, 4):
        rows = await connection.execute(
            sa.select(Part.content)
            .where(Part.user_id == manifest["user_id"], Part.part_index >= start, Part.part_index < start + 4)
            .order_by(Part.part_index)
        )
        for part in rows.scalars():
            data.write(part)
    if data.tell() != size:
        raise ConflictError("Переданный файл неполный. Выбери файл заново.")
    return data.getvalue()


async def complete(connection, user_id):
    """Release temporary bytes and retain confirmation for a lost response."""
    await connection.execute(sa.delete(Part).where(Part.user_id == user_id))
    await connection.execute(
        sa.update(Upload)
        .where(Upload.user_id == user_id)
        .values(
            completed=True,
            updated_at=utcnow(),
        )
    )
