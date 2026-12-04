"""Submit entry documents through the same scoped, durable request lifecycle."""

from uuid import uuid4

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.database import models as db
from sw_bot.messages import text as copy_text
from sw_bot.modules.registration.access import load_registration_state, normalize_registration
from sw_bot.modules.workflow.access import load_request_context
from sw_bot.modules.workflow.queries import find_submission_retry, load_request_view
from sw_bot.modules.workflow.storage import add, notify, one


async def _notify_questionnaire_reviewers(connection, request_id, submitter_user_id, questionnaire_url):
    """Send registration notices only to active reviewers other than the author."""
    recipients = await connection.execute(
        sa.select(db.TelegramUser.user_id)
        .where(
            db.TelegramUser.is_questionnaire_reviewer.is_(True),
            db.TelegramUser.is_blocked.is_(False),
            db.TelegramUser.user_id != submitter_user_id,
        )
        .order_by(db.TelegramUser.user_id)
    )
    for user_id in recipients.scalars():
        await notify(
            connection,
            request_id=request_id,
            recipient_user_id=user_id,
            event_type="questionnaire_submitted",
            text=copy_text("questionnaire.submitted", request_id=request_id, url=questionnaire_url),
        )


async def require_registration_available(connection, actor):
    """Serialize registration against playing characters and pending initial imports."""
    active = await one(connection, db.Character, db.Character.user_id == actor.user_id, db.Character.status == "active")
    if active is not None:
        raise ConflictError(copy_text("dossiers.service.DossierImportService._available.text_01"))
    pending = (
        await connection.execute(
            sa.select(db.Request.request_id)
            .where(
                db.Request.submitter_user_id == actor.user_id,
                db.Request.status == "pending",
                sa.or_(
                    sa.exists(sa.select(1).where(db.DossierImport.request_id == db.Request.request_id)),
                    sa.exists(
                        sa.select(1).where(
                            db.CharacterProfileRequestDetail.request_id == db.Request.request_id,
                            db.CharacterProfileRequestDetail.operation == "create",
                        )
                    ),
                ),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if pending is not None:
        raise ConflictError(copy_text("registration.service.require_registration_available.text_02", pending=pending))


async def registration_village(connection, village_id):
    """Resolve an active intended village without exposing unrelated private data."""
    from sw_bot.modules.economy.effects import positive_id  # pylint: disable=import-outside-toplevel

    positive_id(village_id)
    village = await one(connection, db.Village, db.Village.village_id == village_id)
    if village is None or village["status"] != "active":
        raise ApplicationValidationError(copy_text("registration.service.registration_village.text_01"))
    return village


class RegistrationService:
    """Approve questionnaire and origin links before authorizing dossier uploads."""

    def __init__(self, operations):
        """Bind the registration service to actor-scoped database operations."""
        self._operations = operations

    async def get_state(self, *, telegram_id):
        """Return the current attempt, including rejection feedback and unused approval."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            return await load_registration_state(operation.connection, operation.actor.user_id)

    async def submit(
        self,
        *,
        telegram_id,
        village_id,
        questionnaire_url,
        origin_post_urls,
        clan_id=None,
        clanless_bonus_kind=None,
        submission_key=None,
    ):
        """Freeze normalized references and notify eligible reviewers in one transaction."""
        normalized = normalize_registration(
            village_id=village_id,
            questionnaire_url=questionnaire_url,
            origin_post_urls=origin_post_urls,
            clan_id=clan_id,
            clanless_bonus_kind=clanless_bonus_kind,
        )
        if submission_key is not None and (
            not isinstance(submission_key, str) or not submission_key.strip() or len(submission_key) > 96
        ):
            raise ApplicationValidationError(copy_text("registration.service.RegistrationService.submit.text_01"))
        key = submission_key or uuid4().hex
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            connection, actor = operation.connection, operation.actor
            retry = await find_submission_retry(connection, actor, key, "character_registration")
            if retry is not None:
                return retry
            await require_registration_available(connection, actor)
            state = await load_registration_state(connection, actor.user_id)
            if state.state == "pending":
                raise ConflictError(
                    copy_text("registration.service.RegistrationService.submit.text_02", request_id=state.request_id)
                )
            await registration_village(connection, village_id)
            if clan_id is not None:
                clan = await one(connection, db.Clan, db.Clan.clan_id == clan_id)
                if clan is None or clan["village_id"] not in {None, village_id}:
                    raise ApplicationValidationError(
                        copy_text("registration.access.validate_registration_decision.text_06")
                    )
            request_id = await add(
                connection,
                db.Request,
                request_type="character_registration",
                submitter_user_id=actor.user_id,
                subject_village_id=village_id,
                submission_key=key,
            )
            await add(connection, db.CharacterRegistrationRequestDetail, request_id=request_id, **normalized)
            await _notify_questionnaire_reviewers(
                connection, request_id, actor.user_id, normalized["questionnaire_url"]
            )
            return await load_request_view(
                connection, await load_request_context(connection, actor, request_id), viewer=actor
            )
