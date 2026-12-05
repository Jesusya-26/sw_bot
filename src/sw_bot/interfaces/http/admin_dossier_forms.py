"""Use the native dossier forms for characters in an administrator's current scope."""

import asyncio
import hmac
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from sw_bot.application.errors import CharacterUnavailableError
from sw_bot.application.policies import require_village_admin
from sw_bot.integrations.documents.extract import DocumentExtractionError, extract_text
from sw_bot.interfaces.documents.raw_dossier import MAX_RAW_CHARS
from sw_bot.interfaces.http.player_access import PlayerIdentity
from sw_bot.interfaces.http.player_requests import (
    NotificationRecipients,
    PlayerCommand,
    ProfileCommand,
    ProfileSubmission,
    RecipientId,
    _body,
    _summary,
    profile_preview_result,
    recipient_ids,
)
from sw_bot.interfaces.http.player_sections import (
    Catalog,
    DossierTextPatch,
    Proof,
    RawDossierPatch,
    RawScope,
    ReviewedRawDossierPatch,
    ReviewedSectionPatch,
    SectionPatch,
    _invalid_fields,
    _signature,
    _signed_preview,
    _verified_proof,
    raw_editor_payload,
    review_recipient_options,
)
from sw_bot.interfaces.http.web_http import PRIVATE, RecordId, read_json_model, read_upload
from sw_bot.interfaces.telegram.handlers.form_common import effect_change_rows
from sw_bot.modules.workflow.section_edits import SectionFieldError
from sw_bot.shared.errors.common import AccessDeniedError

router = APIRouter(prefix="/characters/{character_id}", include_in_schema=False)
Section = Literal["stats", "equipment", "combat", "social", "features", "genomes", "statistics"]
CharacterStatus = Literal["active", "dead", "archived"]
DossierTextMode = Literal["raw", "target"]


class StatusChanges(BaseModel):
    """Keep the request within the four administrative profile fields."""

    model_config = ConfigDict(extra="forbid", strict=True)
    status: CharacterStatus | None = None
    rank_id: RecipientId | None = None
    clan_id: RecipientId | None = None
    village_id: RecipientId | None = None

    @model_validator(mode="after")
    def fields_present(self):
        """Allow clearing the clan or village while requiring a status or rank when supplied."""
        if not self.model_fields_set or any(
            field in self.model_fields_set and getattr(self, field) is None for field in ("status", "rank_id")
        ):
            raise ValueError("Invalid status fields.")
        return self


class StatusSubmission(PlayerCommand):
    """Submit changes against the exact game profile drawn by the editor."""

    profile_version: Annotated[int, Field(ge=1, lt=2**63)]
    changes: StatusChanges
    notification_recipients: NotificationRecipients = None

    def changed_fields(self):
        """Keep nullable affiliations and convert references to database keys."""
        return {
            key: int(value) if value is not None and key.endswith("_id") else value
            for key, value in self.changes.model_dump(exclude_unset=True).items()
        }


class ReviewedTargetPatch(DossierTextPatch):
    """Accept a target only after its administrative preview was confirmed."""

    proof: Proof
    notification_recipients: NotificationRecipients = None


def _services(request):
    """Resolve the application services for the current editing request."""
    return request.app.state.runtime.services


async def _character_command(request, character_id, model, *, text=False):
    """Parse a command and keep its submitted character consistent with the URL."""
    command = (
        await read_json_model(request, model, maximum=1_600_000, invalid="Проверь текст досье.")
        if text
        else await _body(request, model)
    )
    if int(command.character_id) != character_id:
        raise HTTPException(422, "Редактор открыт для другого персонажа.", headers=PRIVATE)
    return command


async def _editable_dossier(services, telegram_id, character_id, *, sections=None):
    """Recheck current administrative scope before reading or extracting text."""
    dossier = await services.character_queries.get_dossier(
        telegram_id=telegram_id, character_id=character_id, sections=sections, administrative=True
    )
    if dossier.status != "active":
        raise CharacterUnavailableError(character_id)
    return dossier


@router.get("/dossier/raw")
async def dossier_raw(
    request: Request, response: Response, telegram_id: PlayerIdentity, character_id: RecordId, section: RawScope = "all"
):
    """Open the current printable dossier for administrative text editing."""
    response.headers.update(PRIVATE)
    dossier = await _editable_dossier(_services(request), telegram_id, character_id)
    return raw_editor_payload(dossier, section)


@router.get("/dossier/target")
async def dossier_target(request: Request, response: Response, telegram_id: PlayerIdentity, character_id: RecordId):
    """Return the selected character's current target-dossier template."""
    response.headers.update(PRIVATE)
    text = await _services(request).dossier_changes.get_target_text(
        telegram_id=telegram_id, character_id=character_id, administrative=True
    )
    return {"character_id": str(character_id), "text": text}


@router.post("/dossier/target/extract")
async def target_extract(
    request: Request,
    response: Response,
    telegram_id: PlayerIdentity,
    character_id: RecordId,
    filename: Annotated[str, Query(min_length=1, max_length=256)],
):
    """Extract editable text from a dossier file without writing a proposal."""
    response.headers.update(PRIVATE)
    await _editable_dossier(_services(request), telegram_id, character_id, sections=())
    content = await read_upload(request)
    try:
        text = await asyncio.to_thread(extract_text, content, filename, strip_page_numbers=True)
    except DocumentExtractionError as failure:
        raise HTTPException(422, str(failure), headers=PRIVATE) from None
    if len(text) > MAX_RAW_CHARS:
        raise HTTPException(422, "Текст досье больше 250 000 знаков.", headers=PRIVATE)
    return {"text": text}


@router.post("/dossier/{mode}/preview")
async def dossier_text_preview(
    request: Request, response: Response, telegram_id: PlayerIdentity, character_id: RecordId, mode: DossierTextMode
):
    """Return the administrative diff against the authorized character."""
    response.headers.update(PRIVATE)
    patch = await _character_command(
        request, character_id, RawDossierPatch if mode == "raw" else DossierTextPatch, text=True
    )
    services = _services(request)
    comparison = await services.dossier_changes.preview_target(
        telegram_id=telegram_id,
        character_id=character_id,
        text=patch.text,
        player_export=patch.compare_export() if isinstance(patch, RawDossierPatch) else None,
        administrative=True,
    )
    changes = comparison["changes"]
    if mode == "raw":
        rows = comparison["display_changes"] if changes else []
    else:
        rows = [
            {"label": label, "before": before, "after": after}
            for _, label, before, after in await effect_change_rows(services, telegram_id, changes)
        ]
    return _signed_preview(rows, comparison["proof"], scope=f"admin-{mode}:")


@router.post("/dossier/{mode}/submit")
async def dossier_text_submit(
    request: Request, response: Response, telegram_id: PlayerIdentity, character_id: RecordId, mode: DossierTextMode
):
    """Recheck the administrative preview and submit one moderated request."""
    response.headers.update(PRIVATE)
    patch = await _character_command(
        request, character_id, ReviewedRawDossierPatch if mode == "raw" else ReviewedTargetPatch, text=True
    )
    raw = {}
    if isinstance(patch, ReviewedRawDossierPatch):
        raw = {
            "player_export": patch.compare_export(),
            "basis_post_id": int(patch.basis_post_id) if patch.basis_post_id is not None else None,
            "post_urls": patch.post_urls,
            "post_type": patch.post_type,
        }
    item = await _services(request).dossier_changes.submit_target(
        telegram_id=telegram_id,
        character_id=character_id,
        text=patch.text,
        proof=_verified_proof(patch.proof, scope=f"admin-{mode}:"),
        reason=patch.reason or ("Правки в текстовом редакторе досье" if mode == "raw" else "Импорт целевого досье"),
        submission_key=patch.submission_key,
        recipient_user_ids=recipient_ids(patch.notification_recipients),
        administrative=True,
        **raw,
    )
    return {"request": _summary(item)}


@router.get("/notification-recipients")
async def notification_recipients(
    request: Request, response: Response, telegram_id: PlayerIdentity, character_id: RecordId
):
    """List notification candidates for a dossier in the administrator's scope."""
    response.headers.update(PRIVATE)
    return await review_recipient_options(_services(request), telegram_id, character_id, administrative=True)


@router.get("/sections/{section}/edit")
async def section_edit(
    request: Request, response: Response, telegram_id: PlayerIdentity, character_id: RecordId, section: Section
):
    """Return one editable dossier section for a character within the administrator's scope."""
    response.headers.update(PRIVATE)
    return await _services(request).dossier_changes.player_section(
        telegram_id=telegram_id,
        character_id=character_id,
        section=section,
        administrative=True,
    )


@router.get("/catalog/{kind}")
async def catalog_suggestions(
    request: Request,
    telegram_id: PlayerIdentity,
    character_id: RecordId,
    kind: Catalog,
    q: Annotated[str, Query(min_length=1, max_length=100)],
):
    """Search the allowed catalog entries for the selected character's editor."""
    matches = await _services(request).dossier_changes.player_catalog(
        telegram_id=telegram_id,
        character_id=character_id,
        kind=kind,
        query=q,
        administrative=True,
    )
    return JSONResponse(jsonable_encoder({"matches": matches}), headers=PRIVATE)


@router.post("/sections/{section}/preview")
async def section_preview(
    request: Request, response: Response, telegram_id: PlayerIdentity, character_id: RecordId, section: Section
):
    """Return the proposed field changes and proof bound to the administrative workflow."""
    response.headers.update(PRIVATE)
    command = await _character_command(request, character_id, SectionPatch)
    try:
        changes, proof = await _services(request).dossier_changes.preview_player_section(
            telegram_id=telegram_id,
            edit=command.edit(section),
            administrative=True,
        )
    except SectionFieldError as failure:
        raise _invalid_fields(failure) from None
    return {"changes": changes, "proof": f"{proof}.{_signature('admin:' + proof)}"}


@router.post("/sections/{section}/submit")
async def section_submit(
    request: Request, response: Response, telegram_id: PlayerIdentity, character_id: RecordId, section: Section
):
    """Verify the administrative preview before queuing the section changes for review."""
    response.headers.update(PRIVATE)
    command = await _character_command(request, character_id, ReviewedSectionPatch)
    proof, signature = command.proof.split(".")
    if not hmac.compare_digest(signature, _signature("admin:" + proof)):
        raise HTTPException(409, "Проверь изменения ещё раз перед отправкой.", headers=PRIVATE)
    try:
        item = await _services(request).dossier_changes.submit_player_section(
            telegram_id=telegram_id,
            edit=command.edit(section),
            proof=proof,
            administrative=True,
            recipient_user_ids=recipient_ids(command.notification_recipients),
        )
    except SectionFieldError as failure:
        raise _invalid_fields(failure) from None
    return {"request": _summary(item)}


@router.post("/profile/preview")
async def profile_preview(request: Request, response: Response, telegram_id: PlayerIdentity, character_id: RecordId):
    """Compare proposed edits with the current character profile before submit."""
    response.headers.update(PRIVATE)
    command = await _character_command(request, character_id, ProfileCommand)
    differences = await _services(request).workflow.submissions.preview_player_profile(
        telegram_id=telegram_id,
        administrative=True,
        **command.arguments(),
    )
    return profile_preview_result(command, differences)


@router.post("/profile/submit")
async def profile_submit(request: Request, response: Response, telegram_id: PlayerIdentity, character_id: RecordId):
    """Submit authorized profile changes and the chosen review notification recipients."""
    response.headers.update(PRIVATE)
    command = await _character_command(request, character_id, ProfileSubmission)
    item = await _services(request).workflow.submissions.submit_player_profile(
        telegram_id=telegram_id,
        administrative=True,
        submission_key=command.submission_key,
        recipient_user_ids=recipient_ids(command.notification_recipients),
        **command.arguments(),
    )
    return _summary(item)


async def _catalog_options(services, telegram_id, kind):
    """Return labels for all choices supported by the game profile command."""
    catalog = []
    while True:
        page = await services.catalogs.search_entries(telegram_id=telegram_id, kind=kind, limit=50, offset=len(catalog))
        catalog.extend(page)
        if len(page) < 50:
            break
    if kind == "rank":
        catalog.sort(key=lambda entry: (entry["sort_order"], entry["name"]))
    return [{"id": str(row[kind + "_id"]), "name": row["name"]} for row in catalog]


@router.get("/status/edit")
async def status_edit(request: Request, response: Response, telegram_id: PlayerIdentity, character_id: RecordId):
    """Read the current profile and named status-edit choices in the administrator's scope."""
    response.headers.update(PRIVATE)
    services = _services(request)
    actor = await services.identity.get_actor(telegram_id=telegram_id)
    try:
        dossier = await services.character_queries.get_dossier(
            telegram_id=telegram_id, character_id=character_id, sections=("profile",)
        )
        require_village_admin(actor, dossier.village_id)
    except AccessDeniedError as exc:
        raise HTTPException(403, "Этот персонаж вне твоих полномочий.", headers=PRIVATE) from exc
    profile = dossier.sections["profile"]
    catalogs = {}
    for kind in ("rank", "clan", "village"):
        if kind == "village" and not actor.is_superadmin:
            continue
        catalogs[kind] = await _catalog_options(services, telegram_id, kind)
    return {
        "name": dossier.name,
        "profile_version": dossier.profile_version,
        "status": dossier.status,
        "catalogs": catalogs,
        "current": {
            kind: {"id": str(profile[kind + "_id"]) if profile[kind + "_id"] else None, "name": profile[kind]}
            for kind in catalogs
        },
    }


@router.post("/status/edit", status_code=201)
async def status_submit(request: Request, response: Response, telegram_id: PlayerIdentity, character_id: RecordId):
    """Queue one administrative status request with the current permissions and revision."""
    response.headers.update(PRIVATE)
    command = await _character_command(request, character_id, StatusSubmission)
    try:
        item = await _services(request).workflow.submit_status_change(
            telegram_id=telegram_id,
            character_id=character_id,
            changes=command.changed_fields(),
            submission_key=command.submission_key,
            recipient_user_ids=recipient_ids(command.notification_recipients),
            profile_version=command.profile_version,
        )
    except AccessDeniedError as exc:
        raise HTTPException(403, "Для этой правки недостаточно прав.", headers=PRIVATE) from exc
    return _summary(item)
