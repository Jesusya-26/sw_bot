"""Connection-scoped authorization against current character ownership and village."""

from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from sw_bot.application.character_access import require_character_access, require_subject_access
from sw_bot.application.errors import CharacterNotFoundError, RequestNotFoundError
from sw_bot.application.identity import Actor
from sw_bot.application.policies import require_questionnaire_access, require_village_admin
from sw_bot.database.models import Character, Request
from sw_bot.modules.economy.effect_handlers.validation import positive_id
from sw_bot.modules.missions.access import authorize_review
from sw_bot.modules.workflow.storage import one

WorkflowRow = dict[str, Any]


async def load_character_context(
    connection: AsyncConnection, actor: Actor, character_id: int, *, admin: bool = False, lock: bool = False
) -> WorkflowRow:
    """Load a character and authorize access using its current village."""
    positive_id(character_id)
    row = await one(connection, Character, Character.character_id == character_id, lock=lock)
    if row is None:
        raise CharacterNotFoundError(character_id)
    await require_character_access(connection, actor, row, admin=admin)
    return row


async def load_request_context(
    connection: AsyncConnection, actor: Actor, request_id: int, *, review: bool = False, lock: bool = False
) -> WorkflowRow:
    """Resolve current ownership and village before authorizing a request."""
    row = await one(connection, Request, Request.request_id == positive_id(request_id), lock=lock)
    if row is None:
        raise RequestNotFoundError(request_id)
    if row["request_type"] == "character_registration":
        require_questionnaire_access(
            actor, submitter_user_id=row["submitter_user_id"], request_id=request_id, review=review
        )
        return {
            **row,
            "resolved_character_id": None,
            "current_village_id": row["subject_village_id"],
            "owner_user_id": row["submitter_user_id"],
        }
    owner, village = (row["submitter_user_id"], row["subject_village_id"])
    character = None
    if row["subject_character_id"] is not None:
        character = await one(connection, Character, Character.character_id == row["subject_character_id"])
        if character is None:
            raise CharacterNotFoundError(row["subject_character_id"])
    else:
        character = await one(
            connection,
            Character,
            sa.or_(
                Character.creation_request_id == row["request_id"],
                Character.registration_request_id == row["request_id"],
            ),
        )
    if character is not None:
        owner, village = (character["user_id"], character["village_id"])
    row["resolved_character_id"] = character["character_id"] if character else None
    await require_subject_access(
        connection, actor, owner_user_id=owner, village_id=village, subject=(request_id, "request")
    )
    if review:
        if row["request_type"] == "mission":
            await authorize_review(connection, actor, row)
        else:
            require_village_admin(actor, village)
    elif owner != actor.user_id:
        require_village_admin(actor, village)
    row["current_village_id"] = village
    row["owner_user_id"] = owner
    return row
