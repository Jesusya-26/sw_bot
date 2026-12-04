"""Small explicit rules shared by concrete business scenarios."""

from sw_bot.application.errors import BlockedActorError
from sw_bot.application.identity import Actor
from sw_bot.shared.errors.common import AccessDeniedError


def require_unblocked(actor: Actor) -> None:
    """Stop blocked accounts before any role or ownership exception can grant access."""
    if actor.is_blocked:
        raise BlockedActorError()


def require_village_admin(actor: Actor, village_id: int | None) -> None:
    """Permit an unblocked superadmin or a user assigned to the specified village."""
    require_unblocked(actor)
    if actor.is_superadmin:
        return
    if village_id is None or village_id not in actor.admin_village_ids:
        raise AccessDeniedError(village_id, "village")


def require_owner(actor: Actor, owner_user_id: int, *, entity: str, entity_id: int) -> None:
    """Require the current account to own the target record, including for superadmins."""
    require_unblocked(actor)
    if actor.user_id != owner_user_id:
        raise AccessDeniedError(entity_id, entity)


def require_questionnaire_access(actor: Actor, *, submitter_user_id: int, request_id: int, review: bool) -> None:
    """Allow the author to read and an independent questionnaire reviewer to decide."""
    require_unblocked(actor)
    if actor.is_superadmin:
        return
    if actor.user_id == submitter_user_id:
        if not review:
            return
    elif actor.is_questionnaire_reviewer:
        return
    raise AccessDeniedError(request_id, "request")
