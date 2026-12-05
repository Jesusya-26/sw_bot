"""Public request facade; transactional behavior lives in focused use-case modules."""

# Compatibility facade methods retain the existing explicit keyword contracts.
# pylint: disable=too-many-arguments

from datetime import datetime

from sw_bot.application.operations import OperationFactory
from sw_bot.modules.workflow.access import WorkflowRow
from sw_bot.modules.workflow.contracts import DecisionPreview, DraftDTO, RequestDTO
from sw_bot.modules.workflow.moderation import RequestModeration
from sw_bot.modules.workflow.queries import RequestQueries, ReviewQueueSort
from sw_bot.modules.workflow.review_recipients import ReviewRecipients
from sw_bot.modules.workflow.submissions import RequestSubmissions


class WorkflowService:
    """Stable application facade composed from focused request use-case services."""

    def __init__(self, operations: OperationFactory) -> None:
        """Share one operation factory without sharing transactions between calls."""
        self.queries = RequestQueries(operations)
        self.submissions = RequestSubmissions(operations)
        self.recipients = ReviewRecipients(operations)
        self.moderation = RequestModeration(operations)

    async def list_notification_recipients(
        self,
        *,
        telegram_id: int,
        character_id: int | None = None,
        draft_id: int | None = None,
        mission_id: int | None = None,
    ) -> list[WorkflowRow]:
        """List notification candidates for one authorized submission context."""
        return await self.recipients.list_notification_recipients(
            telegram_id=telegram_id, character_id=character_id, draft_id=draft_id, mission_id=mission_id
        )

    async def get_request(self, *, telegram_id: int, request_id: int) -> RequestDTO:
        """Read a request using current character ownership and village access."""
        return await self.queries.get_request(telegram_id=telegram_id, request_id=request_id)

    async def list_sources(self, *, telegram_id: int, request_id: int) -> tuple[WorkflowRow, ...]:
        """Return source metadata only after authorizing its linked request."""
        return await self.queries.list_sources(telegram_id=telegram_id, request_id=request_id)

    async def list_my_requests(
        self, *, telegram_id: int, status: str | None = None, limit: int = 20, offset: int = 0
    ) -> list[RequestDTO]:
        """List submissions still visible under current subject ownership."""
        return await self.queries.list_my_requests(telegram_id=telegram_id, status=status, limit=limit, offset=offset)

    async def list_review_queue(
        self,
        *,
        telegram_id: int,
        status: str | None = "pending",
        request_type: str | None = None,
        village_id: int | None = None,
        submitter_user_id: int | None = None,
        limit: int = 20,
        offset: int = 0,
        sort: ReviewQueueSort = "priority",
    ) -> list[RequestDTO]:
        """List requests in the reviewer's current village scope."""
        return await self.queries.list_review_queue(
            telegram_id=telegram_id,
            status=status,
            request_type=request_type,
            village_id=village_id,
            submitter_user_id=submitter_user_id,
            limit=limit,
            offset=offset,
            sort=sort,
        )

    async def list_character_posts(
        self, *, telegram_id: int, character_id: int, limit: int = 20, offset: int = 0
    ) -> list[WorkflowRow]:
        """List accepted posts after checking current character access."""
        return await self.queries.list_character_posts(
            telegram_id=telegram_id, character_id=character_id, limit=limit, offset=offset
        )

    async def count_review_queue(
        self,
        *,
        telegram_id: int,
        status: str | None = "pending",
        request_type: str | None = None,
        village_id: int | None = None,
        submitter_user_id: int | None = None,
    ) -> int:
        """Count requests under the same current-scope policy as queue pages."""
        return await self.queries.count_review_queue(
            telegram_id=telegram_id,
            status=status,
            request_type=request_type,
            village_id=village_id,
            submitter_user_id=submitter_user_id,
        )

    async def list_review_filter_options(
        self, *, telegram_id: int, kind: str, status: str | None = "pending", limit: int = 10, offset: int = 0
    ) -> list[WorkflowRow]:
        """List filter values solely from the reviewer's currently visible requests."""
        return await self.queries.list_review_filter_options(
            telegram_id=telegram_id, kind=kind, status=status, limit=limit, offset=offset
        )

    async def get_post(self, *, telegram_id: int, post_id: int) -> WorkflowRow:
        """Load an accepted post within the character's current access scope."""
        return await self.queries.get_post(telegram_id=telegram_id, post_id=post_id)

    async def submit_post(
        self,
        *,
        telegram_id: int,
        character_id: int,
        url: str | list[str],
        post_type: str,
        submission_key: str | None = None,
        posted_at: datetime | None = None,
        comment: str | None = None,
        content: str | None = None,
        requested_changes: list[WorkflowRow] | None = None,
        recipient_user_ids: list[int] | None = None,
    ) -> RequestDTO:
        """Submit an owned active character's post exactly once per submission key."""
        return await self.submissions.submit_post(
            telegram_id=telegram_id,
            character_id=character_id,
            url=url,
            post_type=post_type,
            submission_key=submission_key,
            posted_at=posted_at,
            comment=comment,
            content=content,
            requested_changes=requested_changes,
            recipient_user_ids=recipient_user_ids,
        )

    async def submit_profile_change(
        self,
        *,
        telegram_id: int,
        character_id: int,
        changes: WorkflowRow | None,
        submission_key: str | None = None,
        recipient_user_ids: list[int] | None = None,
    ) -> RequestDTO:
        """Propose a profile snapshot with an optimistic profile version."""
        return await self.submissions.submit_profile_change(
            telegram_id=telegram_id,
            character_id=character_id,
            changes=changes,
            submission_key=submission_key,
            recipient_user_ids=recipient_user_ids,
        )

    async def submit_status_change(
        self,
        *,
        telegram_id: int,
        character_id: int,
        changes: WorkflowRow | None = None,
        status: str | None = None,
        submission_key: str | None = None,
        recipient_user_ids: list[int] | None = None,
        profile_version: int | None = None,
    ) -> RequestDTO:
        """Propose administrative profile changes within the actor's current scope."""
        return await self.submissions.submit_status_change(
            telegram_id=telegram_id,
            character_id=character_id,
            changes=changes,
            status=status,
            submission_key=submission_key,
            recipient_user_ids=recipient_user_ids,
            profile_version=profile_version,
        )

    async def submit_adjustment(
        self,
        *,
        telegram_id: int,
        character_id: int,
        effects: list[WorkflowRow] | None,
        description: str | None,
        submission_key: str | None = None,
        recipient_user_ids: list[int] | None = None,
    ) -> RequestDTO:
        """Submit scoped manual effects for later atomic approval."""
        return await self.submissions.submit_adjustment(
            telegram_id=telegram_id,
            character_id=character_id,
            effects=effects,
            description=description,
            submission_key=submission_key,
            recipient_user_ids=recipient_user_ids,
        )

    async def cancel_request(self, *, telegram_id: int, request_id: int) -> RequestDTO:
        """Cancel an owned pending request while serializing competing decisions."""
        return await self.submissions.cancel_request(telegram_id=telegram_id, request_id=request_id)

    async def get_review_card(self, *, telegram_id: int, request_id: int) -> DecisionPreview:
        """Return a validated, non-mutating preview of the reviewer's draft."""
        return await self.moderation.get_review_card(telegram_id=telegram_id, request_id=request_id)

    async def save_review_draft(
        self,
        *,
        telegram_id: int,
        request_id: int,
        snapshot: WorkflowRow | None = None,
        effects: list[WorkflowRow] | None = None,
        resolutions: WorkflowRow | None = None,
        expected_revision: int | None = None,
        expected_version: int | None = None,
    ) -> DraftDTO:
        """Update a separate reviewer draft without mutating submitted material."""
        return await self.moderation.save_review_draft(
            telegram_id=telegram_id,
            request_id=request_id,
            snapshot=snapshot,
            effects=effects,
            resolutions=resolutions,
            expected_revision=expected_revision,
            expected_version=expected_version,
        )

    async def confirm_import_clan(self, *, telegram_id: int, request_id: int, expected_revision: int) -> DraftDTO:
        """Record an explicit clan correction in an initial dossier review."""
        return await self.moderation.confirm_import_clan(
            telegram_id=telegram_id, request_id=request_id, expected_revision=expected_revision
        )

    async def preview_decision(self, *, telegram_id: int, request_id: int) -> DecisionPreview:
        """Validate the current review snapshot and project its effects without writes."""
        return await self.moderation.preview_decision(telegram_id=telegram_id, request_id=request_id)

    async def validate_effects(self, *, telegram_id: int, effects: list[WorkflowRow] | None) -> tuple[str, ...]:
        """Validate proposed effects using administration rights, allowing own proposals."""
        return await self.moderation.validate_effects(telegram_id=telegram_id, effects=effects)

    async def preview_effects(self, *, telegram_id: int, effects: list[WorkflowRow] | None) -> tuple[WorkflowRow, ...]:
        """Project proposed effects without applying them."""
        return await self.moderation.preview_effects(telegram_id=telegram_id, effects=effects)

    async def approve_request(
        self,
        *,
        telegram_id: int,
        request_id: int,
        expected_revision: int | None = None,
        expected_version: int | None = None,
    ) -> RequestDTO:
        """Apply a decision, close reviews and enqueue notifications in one transaction."""
        return await self.moderation.approve_request(
            telegram_id=telegram_id,
            request_id=request_id,
            expected_revision=expected_revision,
            expected_version=expected_version,
        )

    async def reject_request(self, *, telegram_id: int, request_id: int, reason: str) -> RequestDTO:
        """Reject a pending request with a reason and an atomic outbox notification."""
        return await self.moderation.reject_request(telegram_id=telegram_id, request_id=request_id, reason=reason)
