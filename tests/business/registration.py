"""Explicit registration evidence for existing dossier-import test scenarios."""

from datetime import datetime, timezone

import sqlalchemy as sa

from sw_bot.database import models as db
from sw_bot.modules.registration.service import RegistrationService
from sw_bot.modules.workflow.service import WorkflowService


def seed_approved_registration(connection, *, owner_user_id, village_id, reviewer_user_id, clan_id=None):
    """Seed an already reviewed prerequisite in a caller-owned transient fixture."""
    request_id = connection.execute(
        sa.insert(db.Request)
        .values(
            request_type="character_registration",
            status="approved",
            submitter_user_id=owner_user_id,
            subject_village_id=village_id,
            reviewer_user_id=reviewer_user_id,
            decided_at=datetime.now(timezone.utc),
        )
        .returning(db.Request.request_id)
    ).scalar_one()
    connection.execute(
        sa.insert(db.CharacterRegistrationRequestDetail).values(
            request_id=request_id,
            village_id=village_id,
            clan_id=clan_id,
            questionnaire_url=f"https://example.org/fixture/questionnaire/{owner_user_id}",
            origin_post_urls=[f"https://example.org/fixture/origin/{owner_user_id}"] if clan_id else [],
        )
    )
    return request_id


async def approve_registration(operations, *, telegram_id, reviewer_telegram_id, village_id, clan_id=None):
    """Use public services when an integration fixture can await real transactions."""
    request = await RegistrationService(operations).submit(
        telegram_id=telegram_id,
        village_id=village_id,
        clan_id=clan_id,
        questionnaire_url=f"https://example.org/fixture/questionnaire/{telegram_id}",
        origin_post_urls=[f"https://example.org/fixture/origin/{telegram_id}"],
    )
    await WorkflowService(operations).approve_request(telegram_id=reviewer_telegram_id, request_id=request.request_id)
    return request
