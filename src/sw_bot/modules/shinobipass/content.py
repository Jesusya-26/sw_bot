"""Exclusive publications and early-feature availability backed by current membership."""

import re

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.database import models as db
from sw_bot.messages import text as copy_text
from sw_bot.modules.shinobipass import publications as pubs
from sw_bot.modules.shinobipass.access import aware, membership_status, utcnow
from sw_bot.shared.errors.common import AccessDeniedError, EntityNotFoundById


def _validate_publication(title, body, kind, operation_key, feature_key):
    """Validate each literal field before persistence and idempotency comparison."""
    for value, maximum in ((title, 160), (body, 16000), (operation_key, 128)):
        if not isinstance(value, str) or not value.strip() or len(value) > maximum or "\0" in value:
            raise ApplicationValidationError(copy_text("shinobipass.invalid_content"))
    if "\n" in title or "\r" in title:
        raise ApplicationValidationError(copy_text("shinobipass.invalid_content"))
    if not isinstance(kind, str) or kind not in {"exclusive", "early_access"}:
        raise ApplicationValidationError(copy_text("shinobipass.invalid_content"))
    if feature_key is not None:
        if (
            kind != "early_access"
            or not isinstance(feature_key, str)
            or not re.fullmatch(r"[a-z][a-z0-9_.-]{0,95}", feature_key)
        ):
            raise ApplicationValidationError(copy_text("shinobipass.invalid_content"))


class PassContentService:
    """Expose titles publicly while keeping unreleased bodies behind membership checks."""

    def __init__(self, operations):
        """Bind publication operations to authenticated transactions."""
        self._operations = operations

    async def list(self, *, telegram_id: int, offset: int = 0, limit: int = 10):
        """Return bounded teasers without copying protected body text into free responses."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            actor = operation.actor
            active = (await membership_status(operation.connection, actor.user_id)).active
            visible = [db.ShinobipassContent.removed_at.is_(None)]
            if not actor.is_superadmin:
                visible.append(pubs.due(utcnow()))
                if not actor.admin_village_ids:
                    visible.append(
                        sa.or_(
                            db.ShinobipassContent.audience != "admins", db.ShinobipassContent.released_at.is_not(None)
                        )
                    )
            columns = [
                db.ShinobipassContent.audience,
                db.ShinobipassContent.publish_at,
                db.ShinobipassContent.content_id,
                db.ShinobipassContent.title,
                db.ShinobipassContent.kind,
                db.ShinobipassContent.feature_key,
                db.ShinobipassContent.released_at,
            ]
            rows = (
                (
                    await operation.connection.execute(
                        sa.select(*columns)
                        .where(*visible)
                        .order_by(db.ShinobipassContent.content_id.desc())
                        .offset(max(0, offset))
                        .limit(min(11, max(1, limit)))
                    )
                )
                .mappings()
                .all()
            )
            return [
                {**dict(row), "locked": not (active or row["released_at"] or row["audience"] == "all")} for row in rows
            ]

    @staticmethod
    async def _load(connection, content_id, *, lock=False):
        """Locate a live publication, optionally serializing release/removal."""
        query = sa.select(db.ShinobipassContent.__table__).where(
            db.ShinobipassContent.content_id == content_id, db.ShinobipassContent.removed_at.is_(None)
        )
        row = (await connection.execute(query.with_for_update() if lock else query)).mappings().one_or_none()
        if row is None:
            raise EntityNotFoundById(content_id, "shinobipass_content")
        return row

    async def get(self, *, telegram_id: int, content_id: int):
        """Recheck access even when a user reuses a direct callback from an earlier term."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            row = await self._load(operation.connection, content_id)
            if not await pubs.can_read(operation, row):
                raise ApplicationValidationError(copy_text("shinobipass.required"))
            return dict(row)

    async def publish(
        self,
        *,
        telegram_id: int,
        title: str,
        body: str,
        kind: str,
        operation_key: str,
        feature_key: str | None = None,
        audience="pass",
        publish_at=None,
        entities=None,
    ):
        """Publish literal text once after an authenticated superadmin confirmation."""
        # pylint: disable=too-many-arguments
        _validate_publication(title, body, kind, operation_key, feature_key)
        if audience not in pubs.AUDIENCES:
            raise ApplicationValidationError("Выберите аудиторию.")
        when = pubs.schedule(publish_at)
        entities = [] if entities is None else entities
        pubs.validate_entities(title + "\n" + body, entities)
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            self._require_admin(operation.actor)
            values = {
                "title": title,
                "audience": audience,
                "entities": entities,
                "body": body,
                "kind": kind,
                "feature_key": feature_key,
                "actor_user_id": operation.actor.user_id,
            }
            previous = (
                (
                    await operation.connection.execute(
                        sa.select(db.ShinobipassContent.__table__).where(
                            db.ShinobipassContent.operation_key == operation_key
                        )
                    )
                )
                .mappings()
                .one_or_none()
            )
            if previous is not None:
                if aware(previous["publish_at"]) != when or any(
                    previous[key] != value for key, value in values.items()
                ):
                    raise ConflictError(copy_text("shinobipass.retry_conflict"))
                return dict(previous)
            if when and when <= utcnow():
                raise ApplicationValidationError("Время публикации уже прошло. Укажите будущее время.")
            if (
                feature_key is not None
                and (
                    await operation.connection.execute(
                        sa.select(db.ShinobipassContent.content_id).where(
                            db.ShinobipassContent.feature_key == feature_key, db.ShinobipassContent.removed_at.is_(None)
                        )
                    )
                ).first()
            ):
                raise ApplicationValidationError(copy_text("shinobipass.feature_exists"))
            row = (
                (
                    await operation.connection.execute(
                        sa.insert(db.ShinobipassContent)
                        .values(
                            **values,
                            operation_key=operation_key,
                            publish_at=when,
                            released_at=utcnow() if audience == "all" and kind == "early_access" and not when else None,
                        )
                        .returning(*db.ShinobipassContent.__table__.c)
                    )
                )
                .mappings()
                .one()
            )
            if when is None:
                await pubs.queue(operation.connection, row)
            return dict(row)

    @staticmethod
    def _require_admin(actor):
        """Keep publication management restricted to superadmins."""
        if not actor.is_superadmin:
            raise AccessDeniedError(actor.user_id, "shinobipass_content")

    async def release(self, *, telegram_id: int, content_id: int):
        """Make an early feature and its announcement available to everyone."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            self._require_admin(operation.actor)
            row = await self._load(operation.connection, content_id, lock=True)
            if row["kind"] != "early_access":
                raise ApplicationValidationError(copy_text("shinobipass.not_early_content"))
            if row["publish_at"] and aware(row["publish_at"]) > utcnow():
                raise ApplicationValidationError("Сначала дождитесь публикации.")
            if row["released_at"] is None:
                await operation.connection.execute(
                    sa.update(db.ShinobipassContent)
                    .where(db.ShinobipassContent.content_id == content_id)
                    .values(released_at=utcnow())
                )
                await pubs.queue(operation.connection, {**row, "released_at": utcnow()})

    async def remove(self, *, telegram_id: int, content_id: int):
        """Retire a publication and its early feature without deleting its history."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            self._require_admin(operation.actor)
            await operation.connection.execute(
                sa.update(db.ShinobipassContent)
                .where(db.ShinobipassContent.content_id == content_id, db.ShinobipassContent.removed_at.is_(None))
                .values(removed_at=utcnow())
            )

    async def feature_available(self, *, telegram_id: int, feature_key: str):
        """Gate registered future features; their ordinary resource permissions still apply."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            return await pubs.feature_enabled(operation, feature_key)
