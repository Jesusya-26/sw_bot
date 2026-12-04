"""SQL operations for bounded attachment metadata and state transitions."""

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.database import models as db
from sw_bot.messages import text as copy_text
from sw_bot.modules.attachments.access import row_target, target_predicate
from sw_bot.modules.attachments.contracts import AttachmentView
from sw_bot.modules.attachments.validation import MAX_BUILDING_IMAGES, MAX_CHARACTER_IMAGES, MAX_TARGET_FILES
from sw_bot.shared.errors.common import EntityNotFoundById


def project(row, *, can_manage):
    """Expose attachment metadata without revealing internal storage keys or integrity hashes."""
    target_kind, target_id = row_target(row)
    return AttachmentView(
        attachment_id=row["attachment_id"],
        target_kind=target_kind,
        target_id=target_id,
        file_name=row["file_name"],
        media_type=row["media_type"],
        byte_size=row["byte_size"],
        is_image=row["is_image"],
        is_main=row["is_main"],
        created_at=row["created_at"],
        can_manage=can_manage,
    )


async def get_row(connection, attachment_id, *, lock=False):
    """Validate the identifier and load attachment metadata with an optional row lock."""
    if not isinstance(attachment_id, int) or isinstance(attachment_id, bool) or attachment_id < 1:
        raise ApplicationValidationError(copy_text("attachments.storage.get_row.text_01"))
    query = sa.select(db.Attachment).where(db.Attachment.attachment_id == attachment_id)
    row = (await connection.execute(query.with_for_update() if lock else query)).mappings().one_or_none()
    if row is None:
        raise EntityNotFoundById(attachment_id, "attachment")
    return dict(row)


async def lock_target(connection, row):
    """Serialize background reservation expiry with foreground target mutations."""
    target_kind, target_id = row_target(row)
    column = {
        "character": db.Character.character_id,
        "building": db.VillageBuilding.village_building_id,
        "mission": db.Mission.mission_id,
    }[target_kind]
    await connection.execute(sa.select(column).where(column == target_id).with_for_update())


async def main_id(connection, target_kind, target_id):
    """Return a character's ready portrait ID; other target kinds have no main selection."""
    if target_kind != "character":
        return None
    return (
        await connection.execute(
            sa.select(db.Attachment.attachment_id).where(
                target_predicate(target_kind, target_id),
                db.Attachment.is_main.is_(True),
                db.Attachment.state == "ready",
            )
        )
    ).scalar_one_or_none()


async def require_capacity(connection, target_kind, target_id, *, is_image):
    """Enforce file and image limits, counting pending reservations against both."""
    if target_kind == "mission" and not is_image:
        raise ApplicationValidationError(copy_text("attachments.storage.require_capacity.text_01"))
    rows = (
        (
            await connection.execute(
                sa.select(db.Attachment.is_image).where(
                    target_predicate(target_kind, target_id), db.Attachment.state != "deleted"
                )
            )
        )
        .scalars()
        .all()
    )
    if len(rows) >= MAX_TARGET_FILES:
        raise ApplicationValidationError(copy_text("attachments.storage.require_capacity.text_02"))
    image_limit = {"character": MAX_CHARACTER_IMAGES, "building": MAX_BUILDING_IMAGES, "mission": 1}[target_kind]
    if is_image and sum(rows) >= image_limit:
        raise ApplicationValidationError(
            copy_text("attachments.storage.require_capacity.text_03", image_limit=image_limit)
        )


async def choose_fallback_main(connection, character_id):
    """Select the oldest ready image when a character does not already have a portrait."""
    if await main_id(connection, "character", character_id) is not None:
        return
    candidate = (
        await connection.execute(
            sa.select(db.Attachment.attachment_id)
            .where(
                db.Attachment.character_id == character_id,
                db.Attachment.is_image.is_(True),
                db.Attachment.state == "ready",
            )
            .order_by(db.Attachment.attachment_id)
            .limit(1)
        )
    ).scalar_one_or_none()
    if candidate is not None:
        await connection.execute(
            sa.update(db.Attachment).where(db.Attachment.attachment_id == candidate).values(is_main=True)
        )
