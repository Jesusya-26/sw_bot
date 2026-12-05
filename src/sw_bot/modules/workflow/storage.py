"""Small SQL primitives shared by transactional workflow scenarios."""

from copy import deepcopy
from datetime import datetime, timezone

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.database.models import (
    Character,
    CharacterPost,
    NotificationOutbox,
    Request,
    TelegramUser,
    VillageAdmin,
    WorkflowDraft,
)
from sw_bot.messages import text as copy_text
from sw_bot.modules.workflow.contracts import DraftDTO, stored_post_identity


def utcnow():
    """Return an aware UTC timestamp for persisted workflow events."""
    return datetime.now(timezone.utc)


async def accepted_post_identities(connection, character_id):
    """Include older URL spellings when checking a character's registered posts."""
    posts = await connection.execute(
        sa.select(CharacterPost.normalized_url).where(CharacterPost.character_id == character_id)
    )
    return {stored_post_identity(url) for url in posts.scalars()}


async def one(connection, model, *predicates, lock=False):
    """Read one matching model row as a mapping and optionally lock it for update."""
    statement = sa.select(model.__table__).where(*predicates)
    if lock:
        statement = statement.with_for_update()
    row = (await connection.execute(statement)).mappings().one_or_none()
    return dict(row) if row is not None else None


async def add(connection, model, **values):
    """Insert a model row and return its primary key on the current transaction."""
    key = next(iter(model.__table__.primary_key.columns))
    return (await connection.execute(sa.insert(model).values(**values).returning(key))).scalar_one()


def draft_dto(row):
    """Translate a stored draft to the workflow's versioned output contract."""
    return DraftDTO(
        row["draft_id"], row["draft_kind"], row["step"], row["revision"], deepcopy(row["payload"]), row["is_closed"]
    )


async def notify(connection, *, request_id, recipient_user_id, event_type, text, next_action=None):
    """Queue a durable outbox event on the caller's transaction."""
    statement = (
        insert(NotificationOutbox)
        .values(
            request_id=request_id,
            recipient_user_id=recipient_user_id,
            event_type=event_type,
            payload={
                "text": text,
                "request_id": request_id,
                **({"next_action": next_action} if next_action else {}),
            },
            deduplication_key=f"{event_type}:{request_id}:{recipient_user_id}",
        )
        .on_conflict_do_nothing(index_elements=[NotificationOutbox.deduplication_key])
    )
    await connection.execute(statement)


async def eligible_recipients(connection, village_id, *, owner_user_id=None):
    """Return unblocked superadmins and administrators of the current subject village."""
    predicate = TelegramUser.is_superadmin.is_(True)
    protected = False
    if owner_user_id is not None:
        protected = (
            await connection.execute(sa.select(TelegramUser.is_superadmin).where(TelegramUser.user_id == owner_user_id))
        ).scalar_one_or_none() is not False
    if village_id is not None and not protected:
        predicate = sa.or_(
            predicate,
            sa.exists(
                sa.select(1).where(VillageAdmin.user_id == TelegramUser.user_id, VillageAdmin.village_id == village_id)
            ),
        )
    rows = (
        (
            await connection.execute(
                sa.select(
                    TelegramUser.user_id,
                    TelegramUser.username,
                    TelegramUser.first_name,
                    TelegramUser.last_name,
                    TelegramUser.is_superadmin,
                    sa.and_(
                        TelegramUser.is_superadmin.is_(False), TelegramUser.is_questionnaire_reviewer.is_(False)
                    ).label("is_default"),
                )
                .where(TelegramUser.is_blocked.is_(False), predicate)
                .order_by(TelegramUser.user_id)
            )
        )
        .mappings()
        .all()
    )
    return [dict(row) for row in rows]


async def notify_reviewers(connection, request_id, village_id, recipient_user_ids: list[int] | None = None):
    """Validate explicit choices before enqueuing any notification in this transaction."""
    owner = (
        await connection.execute(
            sa.select(sa.func.coalesce(Character.user_id, Request.submitter_user_id))
            .select_from(Request)
            .outerjoin(
                Character,
                sa.or_(
                    Character.character_id == Request.subject_character_id,
                    Character.creation_request_id == Request.request_id,
                    Character.registration_request_id == Request.request_id,
                ),
            )
            .where(Request.request_id == request_id)
        )
    ).scalar_one()
    candidates = await eligible_recipients(connection, village_id, owner_user_id=owner)
    ids = [row["user_id"] for row in candidates if row["is_default"]]
    if recipient_user_ids is not None:
        allowed = {row["user_id"] for row in candidates}
        if (
            not isinstance(recipient_user_ids, list)
            or not recipient_user_ids
            or any(
                isinstance(value, bool) or not isinstance(value, int) or value not in allowed
                for value in recipient_user_ids
            )
        ):
            raise ApplicationValidationError(copy_text("workflow.storage.notify_reviewers.text_01"))
        ids = list(dict.fromkeys(recipient_user_ids))
    for user_id in ids:
        await notify(
            connection,
            request_id=request_id,
            recipient_user_id=user_id,
            event_type="request_submitted",
            text=f"Новая заявка №{request_id}. Откройте очередь рассмотрения.",
        )


async def close_reviews(connection, request_id):
    """Close outstanding review drafts after a request reaches a terminal state."""
    await connection.execute(
        sa.update(WorkflowDraft)
        .where(
            WorkflowDraft.request_id == request_id,
            WorkflowDraft.draft_kind == "review",
            WorkflowDraft.is_closed.is_(False),
        )
        .values(is_closed=True, updated_at=utcnow())
    )
