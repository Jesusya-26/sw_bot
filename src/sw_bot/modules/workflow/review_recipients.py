"""Resolve notification choices from an authorized submission context."""

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.application.policies import require_owner
from sw_bot.database import models as db
from sw_bot.messages import text as copy_text

# Deferred imports keep the shared SQL primitives free of use-case import cycles.
# pylint: disable=import-outside-toplevel,protected-access,too-few-public-methods


class ReviewRecipients:
    """Expose a scoped roster without accepting an arbitrary village identifier."""

    def __init__(self, operations):
        """Bind notification recipient discovery to actor-scoped operations."""
        self._operations = operations

    # One authorized context is resolved within its transaction.
    # pylint: disable-next=too-many-locals
    async def list_notification_recipients(self, *, telegram_id, character_id=None, draft_id=None, mission_id=None):
        """Authorize exactly one existing context before exposing its notification roster."""
        if sum(value is not None for value in (character_id, draft_id, mission_id)) != 1:
            raise ApplicationValidationError(
                copy_text("workflow.review_recipients.ReviewRecipients.list_notification_recipients.text_01")
            )
        # Imports remain local to avoid cycles through shared SQL storage helpers.
        from sw_bot.modules.economy.effects import positive_id
        from sw_bot.modules.workflow.access import load_character_context
        from sw_bot.modules.workflow.storage import eligible_recipients, one

        async with self._operations.by_telegram_id(telegram_id) as operation:
            connection, actor = operation.connection, operation.actor
            if character_id is not None:
                character = await load_character_context(connection, actor, character_id)
                village_id = character["village_id"]
            elif mission_id is not None:
                from sw_bot.modules.missions.access import current_character, load_mission, require_visibility

                mission = await load_mission(connection, mission_id)
                await require_visibility(connection, actor, mission)
                character = await current_character(connection, actor)
                if character is None:
                    raise ApplicationValidationError(
                        copy_text("workflow.review_recipients.ReviewRecipients.list_notification_recipients.text_02")
                    )
                village_id = character["village_id"]
            else:
                from sw_bot.modules.catalogs.lookup import lookup
                from sw_bot.modules.dossiers.service import DossierImportService

                draft = await one(
                    connection,
                    db.WorkflowDraft,
                    db.WorkflowDraft.draft_id == positive_id(draft_id),
                    db.WorkflowDraft.draft_kind == "import",
                    db.WorkflowDraft.is_closed.is_(False),
                )
                if draft is None:
                    raise ApplicationValidationError(copy_text("dossiers.service.DossierImportService._draft.text_01"))
                require_owner(actor, draft["owner_user_id"], entity="draft", entity_id=draft_id)
                preview = DossierImportService._preview(draft)
                if not preview.can_submit:
                    raise ApplicationValidationError(
                        copy_text("workflow.review_recipients.ReviewRecipients.list_notification_recipients.text_04")
                    )
                village_id = None
                reference = preview.snapshot["profile"]["village"]
                if reference:
                    matches = await lookup(connection, "village", reference)
                    if len(matches) == 1:
                        village_id = matches[0]["village_id"]
            owner = (
                character["user_id"] if character_id is not None or mission_id is not None else draft["owner_user_id"]
            )
            return await eligible_recipients(connection, village_id, owner_user_id=owner)
