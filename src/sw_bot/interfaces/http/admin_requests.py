"""Role-scoped rows and filter choices for the administrative request queue."""

from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from sw_bot.application.identity import Actor
from sw_bot.interfaces.http.player_access import PlayerIdentity
from sw_bot.interfaces.http.web_http import PRIVATE
from sw_bot.modules.workflow.contracts import RequestDTO
from sw_bot.modules.workflow.queries import ReviewQueueSort
from sw_bot.shared.errors.common import AccessDeniedError

router = APIRouter(prefix="/app/admin/requests", include_in_schema=False)
PAGE_SIZE = 12
CHOICE_PAGE_SIZE = 20
Status = Literal["auto", "all", "pending", "approved", "rejected", "cancelled"]
Page = Annotated[int, Field(ge=1, lt=2**31)]
FilterId = Annotated[int, Field(gt=0, lt=2**63)]
FORBIDDEN = "Очередь доступна только проверяющим."


class ReviewQueueFilters(BaseModel):
    """Describe the requested queue scope, order and page."""

    status: Status = "auto"
    page: Page = 1
    request_type: str | None = Field(default=None, min_length=1, max_length=48)
    village_id: FilterId | None = None
    submitter_user_id: FilterId | None = None
    summary: bool = False
    sort: ReviewQueueSort | Literal["auto"] = "auto"


class ReviewFilterChoiceQuery(BaseModel):
    """Describe a page of choices for a reviewer filter."""

    kind: Literal["village", "submitter"]
    status: Status = "all"
    page: Page = 1


def _row(item: RequestDTO) -> dict:
    """Serialize only the columns of the queue, without review or submission payloads."""
    description = " ".join((item.description or "")[:241].split())
    if len(description) > 240:
        description = description[:240].rstrip() + "…"
    return {
        "request_id": str(item.request_id),
        "request_type": item.request_type,
        "status": item.status,
        "description": description,
        "submitter": (
            f"@{item.submitter_username}" if item.submitter_username else (item.submitter_display_name or "")
        ),
        "created_at": item.created_at,
    }


def _scope(actor: Actor) -> tuple[bool, tuple[int, ...], bool]:
    """Capture the moderation roles used when filtering the queue and opening a request."""
    return actor.is_superadmin, tuple(sorted(actor.admin_village_ids)), actor.is_questionnaire_reviewer


@router.get("")
async def request_queue(
    request: Request,
    response: Response,
    telegram_id: PlayerIdentity,
    query: Annotated[ReviewQueueFilters, Query()],
) -> dict:
    """Get a page (or just the total) in the caller's current review scope."""
    services = request.app.state.runtime.services
    filters = {
        "telegram_id": telegram_id,
        "status": None if query.status == "all" else query.status,
        "request_type": query.request_type,
        "village_id": query.village_id,
        "submitter_user_id": query.submitter_user_id,
    }
    response.headers.update(PRIVATE)
    try:
        scope = None if query.summary else _scope(await services.identity.get_actor(telegram_id=telegram_id))
        if query.status == "auto":
            pending = await services.moderation.count_review_queue(**{**filters, "status": "pending"})
            filters["status"] = "pending" if pending else "approved"
        total = await services.moderation.count_review_queue(**filters)
        if query.summary:
            return {"total": total}
        sort = query.sort
        if sort == "auto":
            sort = {"pending": "priority", "approved": "decided"}.get(filters["status"], "newest")
        page = min(query.page, max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE))
        items = (
            await services.moderation.list_review_queue(
                **filters, sort=sort, limit=PAGE_SIZE, offset=(page - 1) * PAGE_SIZE
            )
            if total
            else []
        )
        current = _scope(await services.identity.get_actor(telegram_id=telegram_id))
        if not any(current):
            raise HTTPException(403, FORBIDDEN, headers=PRIVATE)
        if scope != current:
            raise HTTPException(409, "Права проверки изменились. Обнови очередь.", headers=PRIVATE)
    except AccessDeniedError:
        raise HTTPException(403, FORBIDDEN, headers=PRIVATE) from None
    return {
        "total": total,
        "page": page,
        "page_size": PAGE_SIZE,
        "items": [_row(item) for item in items],
        "request_scope": _scope_sections(current),
    }


def _scope_sections(scope):
    """Project review permissions to the sections available in the queue."""
    superadmin, villages, reviewer = scope
    return {"questionnaires": superadmin or reviewer, "game": superadmin or bool(villages)}


@router.get("/filter-options")
async def request_filter_options(
    request: Request,
    response: Response,
    telegram_id: PlayerIdentity,
    query: Annotated[ReviewFilterChoiceQuery, Query()],
) -> dict:
    """List villages and submitters that the reviewer is allowed to filter by."""
    response.headers.update(PRIVATE)
    try:
        choices = await request.app.state.runtime.services.moderation.list_review_filter_options(
            telegram_id=telegram_id,
            kind=query.kind,
            status=None if query.status in {"auto", "all"} else query.status,
            limit=CHOICE_PAGE_SIZE + 1,
            offset=(query.page - 1) * CHOICE_PAGE_SIZE,
        )
    except AccessDeniedError:
        raise HTTPException(403, FORBIDDEN, headers=PRIVATE) from None
    return {
        "items": [{"id": str(item["id"]), "label": item["label"]} for item in choices[:CHOICE_PAGE_SIZE]],
        "has_more": len(choices) > CHOICE_PAGE_SIZE,
    }
