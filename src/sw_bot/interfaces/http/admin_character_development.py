"""Use the review queue for native class and element proposals."""

import hmac
from collections import Counter
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field, StringConstraints, model_validator

from sw_bot.application.errors import CharacterUnavailableError
from sw_bot.application.policies import require_village_admin
from sw_bot.interfaces.http.player_access import PlayerIdentity
from sw_bot.interfaces.http.player_requests import (
    NotificationRecipients,
    PlayerCommand,
    RecipientId,
    UrlText,
    _body,
    _summary,
    recipient_ids,
)
from sw_bot.interfaces.http.player_sections import _signature
from sw_bot.interfaces.http.web_http import PRIVATE, RecordId
from sw_bot.modules.workflow.contracts import normalize_post_url
from sw_bot.modules.workflow.target_dossier import proposal_proof

router = APIRouter(prefix="/app/admin/characters/{character_id}/development", include_in_schema=False)
Kind = Literal["class", "element"]
Action = Literal["add", "remove"]
PAGE_SIZE = 25


class DevelopmentEdit(PlayerCommand):
    """Keep effect identifiers scoped to one accepted class or element operation."""

    kind: Kind
    action: Action
    catalog_id: RecipientId
    acquisition_id: RecipientId | None = None
    reason: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=10000, pattern=r"^[^\x00]*$")
    ]
    basis_url: UrlText | None = None

    @model_validator(mode="after")
    def acquisition_for_class_removal(self):
        """Only class removal uses one specific class acquisition."""
        if (self.kind == "class" and self.action == "remove") != (self.acquisition_id is not None):
            raise ValueError("Выберите конкретную запись класса.")
        return self

    def effect(self):
        """Translate the browser selection to the existing structured domain effect."""
        target = {
            "kind": self.kind,
            "character_id": int(self.character_id),
            "action": self.action,
            self.kind + "_id": int(self.catalog_id),
        }
        if self.acquisition_id is not None:
            target["character_class_id"] = int(self.acquisition_id)
        return target


class ReviewedDevelopment(DevelopmentEdit):
    """Require the submitted effect to have passed preview."""

    proof: str = Field(pattern=r"^[a-f0-9]{64}\.[a-f0-9]{64}$")
    notification_recipients: NotificationRecipients = None


class DevelopmentChoiceFilters(BaseModel):
    """Specify the development operation and page of choices."""

    kind: Kind
    action: Action
    q: str = Field(default="", max_length=100)
    offset: int = Field(default=0, ge=0, lt=2**31)


def _services(request):
    """Resolve the shared application services."""
    return request.app.state.runtime.services


def _current_entries(data, kind):
    """Expose named current entries, distinguishing duplicate class acquisitions."""
    if kind == "element":
        return [
            {"id": str(row["element_id"]), "name": row["name"], "detail": row.get("stage_name")}
            for row in [*data["elements"], *data["genomes"]]
        ]
    classes = [row for row in data["classes"] if row["is_active"]]
    counts = Counter(row["name"] for row in classes)
    position = Counter()
    result = []
    for row in classes:
        name = row["name"]
        position[name] += 1
        result.append(
            {
                "id": str(row["class_id"]),
                "name": name,
                "acquisition_id": str(row["character_class_id"]),
                "detail": f"Приобретение {position[name]}" if counts[name] > 1 else None,
            }
        )
    return result


async def _catalog_choices(catalogs, telegram_id, filters, current):
    """Page through the catalog, marking elements the character already owns."""
    rows = await catalogs.search_entries(
        telegram_id=telegram_id,
        kind=filters.kind,
        query=filters.q.strip(),
        limit=PAGE_SIZE + 1,
        offset=filters.offset,
    )
    field = filters.kind + "_id"
    items = [{"id": str(row[field]), "name": row["name"]} for row in rows]
    if filters.kind == "element":
        owned = {row["id"] for row in current}
        return [{**item, "unavailable": item["id"] in owned} for item in items]
    return items


@router.get("")
async def development_choices(
    request: Request,
    response: Response,
    telegram_id: PlayerIdentity,
    character_id: RecordId,
    filters: Annotated[DevelopmentChoiceFilters, Query()],
):
    """Provide current acquisitions for removal and named catalog entries for addition."""
    services = _services(request)
    dossier = await services.character_queries.get_dossier(
        telegram_id=telegram_id, character_id=character_id, sections=("development",)
    )
    require_village_admin(await services.identity.get_actor(telegram_id=telegram_id), dossier.village_id)
    if dossier.status != "active":
        raise CharacterUnavailableError(character_id)
    current = _current_entries(dossier.sections["development"], filters.kind)
    offset = filters.offset
    if filters.action == "remove":
        query = filters.q.strip().casefold()
        matches = [row for row in current if query in row["name"].casefold()]
        items = matches[offset : offset + PAGE_SIZE + 1]
    else:
        items = await _catalog_choices(services.catalogs, telegram_id, filters, current)
    response.headers.update(PRIVATE)
    return {
        "current": current,
        "items": items[:PAGE_SIZE],
        "next_offset": offset + PAGE_SIZE if len(items) > PAGE_SIZE else None,
    }


async def _read(request, character_id, model):
    """Bind the form to the same character as its authorized URL."""
    command = await _body(request, model)
    if int(command.character_id) != character_id:
        raise HTTPException(422, "Редактор открыт для другого персонажа.", headers=PRIVATE)
    return command


@router.post("/preview")
async def preview_development(
    request: Request, response: Response, telegram_id: PlayerIdentity, character_id: RecordId
):
    """Confirm the proposed change against the character's current acquisitions."""
    command = await _read(request, character_id, DevelopmentEdit)
    changes = await _services(request).dossier_changes.preview_changes(
        telegram_id=telegram_id, character_id=character_id, effects=[command.effect()], administrative=True
    )
    if command.basis_url:
        normalize_post_url(command.basis_url)
    proof = proposal_proof(changes)
    response.headers.update(PRIVATE)
    return {"proof": f"{proof}.{_signature('development:' + proof)}"}


@router.post("/submit")
async def submit_development(request: Request, response: Response, telegram_id: PlayerIdentity, character_id: RecordId):
    """Submit one confirmed development effect to the same review queue as the bot."""
    command = await _read(request, character_id, ReviewedDevelopment)
    proof, signature = command.proof.split(".")
    if not hmac.compare_digest(signature, _signature("development:" + proof)):
        raise HTTPException(409, "Проверьте изменения перед отправкой.", headers=PRIVATE)
    proposal = await _services(request).dossier_changes.submit_change(
        telegram_id=telegram_id,
        character_id=character_id,
        effects=[command.effect()],
        reason=command.reason,
        basis_url=command.basis_url,
        submission_key=command.submission_key,
        expected_projection=proof,
        recipient_user_ids=recipient_ids(command.notification_recipients),
        administrative=True,
    )
    response.headers.update(PRIVATE)
    return {"request": _summary(proposal)}
