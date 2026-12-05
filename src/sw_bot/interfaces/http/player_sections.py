"""Edit an owned dossier section and submit its reviewed diff."""

import hmac
import os
from functools import partial
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, RootModel, StringConstraints, field_validator

from sw_bot.interfaces.documents.raw_dossier import (
    MAX_RAW_CHARS,
    MAX_RAW_LINES,
    raw_dossier_revision,
    raw_dossier_text,
    review_raw_dossier,
)
from sw_bot.interfaces.http.player_access import PlayerIdentity
from sw_bot.interfaces.http.player_dossier import _current, _is_current, _services
from sw_bot.interfaces.http.player_requests import (
    CharacterId,
    NotificationRecipients,
    PlayerCommand,
    ProfileChanges,
    RecipientId,
    UrlText,
    _body,
    _summary,
    recipient_ids,
)
from sw_bot.interfaces.http.web_http import PRIVATE, read_json_model
from sw_bot.modules.workflow.contracts import MAX_POST_BATCH, POST_PURPOSES
from sw_bot.modules.workflow.section_edits import DossierEdit, SectionEdit, SectionFieldError

router = APIRouter(prefix="/app/player", include_in_schema=False)
Section = Literal["stats", "equipment", "combat", "social", "genomes", "features", "statistics"]
Catalog = Literal["item", "combat", "social", "author", "sealed-payload", "sealing-operation"]
Digest = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
Value = Annotated[str, StringConstraints(max_length=64)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000, pattern=r"^[^\x00]*$")]
Proof = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}\.[a-f0-9]{64}$")]
RawScope = Literal["all", "overview", "equipment", "combat", "social", "stats", "statistics", "features"]


class CreatePuppet(BaseModel):
    """Create one personal storage group."""

    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["create"]
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256, pattern=r"^[^\x00]*$")]
    description: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000, pattern=r"^[^\x00]*$")] = ""


class MovePuppetModule(BaseModel):
    """Move an existing module stack between personal storage groups."""

    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["move"]
    item_id: RecipientId
    puppet_id: RecipientId | None


class PuppetCommand(RootModel[Annotated[CreatePuppet | MovePuppetModule, Field(discriminator="action")]]):
    """Accept only explicit operations on personal storage."""


@router.get("/dossier/puppets")
async def dossier_puppets(request: Request, response: Response, telegram_id: PlayerIdentity):
    """List the active character's named personal puppets."""
    response.headers.update(PRIVATE)
    return await _services(request).dossier_puppets.list(telegram_id)


@router.post("/dossier/puppets")
async def change_dossier_puppets(request: Request, response: Response, telegram_id: PlayerIdentity):
    """Create a personal puppet or update a module assignment."""
    response.headers.update(PRIVATE)
    command = (await read_json_model(request, PuppetCommand, maximum=16_384, invalid="Проверь данные марионетки.")).root
    service = _services(request).dossier_puppets
    if isinstance(command, CreatePuppet):
        return {"id": await service.create(telegram_id, command.name, command.description)}
    await service.move(telegram_id, int(command.item_id), int(command.puppet_id) if command.puppet_id else None)
    return {}


class Addition(BaseModel):
    """Identify one selected definition and its optional stack quantity."""

    model_config = ConfigDict(extra="forbid", strict=True)
    id: CharacterId
    quantity: Value = "1"
    learning_status: Literal["known", "learning"] | None = None
    initial_training_posts: Value | None = None

    @field_validator("id")
    @classmethod
    def validate_id(cls, value):
        """Keep the selected catalog identifier within the database type."""
        return PlayerCommand.validate_character_id(value)


class FeatureAddition(BaseModel):
    """Keep new personal features limited to the supported user-editable fields."""

    model_config = ConfigDict(extra="forbid", strict=True)
    feature_type: Value
    name: Annotated[str, StringConstraints(max_length=256, pattern=r"^[^\x00]*$")]
    description: Annotated[str, StringConstraints(max_length=10000, pattern=r"^[^\x00]*$")]


class SectionPatch(PlayerCommand):
    """Accept a bounded patch against the displayed section values."""

    revision: Digest
    changes: dict[
        Annotated[str, StringConstraints(min_length=1, max_length=96)],
        Annotated[str, StringConstraints(max_length=10000, pattern=r"^[^\x00]*$")] | bool | None,
    ] = Field(max_length=100)
    additions: list[Addition | FeatureAddition] = Field(max_length=40)
    reason: Reason = ""

    def edit(self, section):
        """Build the application command without transport fields."""
        if any(isinstance(entry, FeatureAddition) != (section == "features") for entry in self.additions):
            raise HTTPException(422, "Проверь записи для добавления в этот раздел.", headers=PRIVATE)
        return SectionEdit(
            int(self.character_id),
            section,
            self.revision,
            self.changes,
            [entry.model_dump(exclude_none=True) for entry in self.additions],
            self.reason,
            self.submission_key,
        )


class ReviewedSectionPatch(SectionPatch):
    """Require the authenticated preview token for submission."""

    proof: Proof
    notification_recipients: NotificationRecipients = None


class DossierProfilePatch(BaseModel):
    """Keep profile versions separate from gameplay section revisions."""

    model_config = ConfigDict(extra="forbid", strict=True)
    profile_version: Annotated[int, Field(ge=1, lt=2**63)]
    changes: ProfileChanges


class DossierPatch(PlayerCommand):
    """Join independently edited sections within the active character."""

    sections: Annotated[dict[Section, SectionPatch], Field(max_length=7)]
    profile: DossierProfilePatch | None = None
    reason: Reason = ""

    def edit(self):
        """Check each draft belongs to this dossier before creating the command."""
        if any(patch.character_id != self.character_id for patch in self.sections.values()):
            raise HTTPException(422, "Все разделы должны относиться к одному персонажу.", headers=PRIVATE)
        return DossierEdit(
            int(self.character_id),
            tuple(self.sections[section].edit(section) for section in sorted(self.sections)),
            self.profile.profile_version if self.profile else None,
            self.profile.changes.model_dump(exclude_unset=True) if self.profile else {},
            self.reason,
            self.submission_key,
        )


class ReviewedDossierPatch(DossierPatch):
    """Bind the submitted form edits to an authenticated preview."""

    proof: Proof
    notification_recipients: NotificationRecipients = None
    basis_post_id: RecipientId | None = None
    post_urls: list[UrlText] = Field(default_factory=list, max_length=MAX_POST_BATCH)
    post_type: Literal["solo", "co_role"] = "solo"


class DossierTextPatch(PlayerCommand):
    """Read bounded dossier text and the reason for the changes."""

    text: Annotated[str, StringConstraints(min_length=1, max_length=MAX_RAW_CHARS, pattern=r"^[^\x00]*$")]
    reason: Reason = ""


class RawDossierPatch(DossierTextPatch):
    """Bind the edited text to a known standard dossier scope and revision."""

    section: RawScope
    revision: Digest

    def compare_export(self):
        """Recheck the chosen scope and base revision within proposal validation."""
        return partial(review_raw_dossier, scope=self.section, revision=self.revision)


class ReviewedRawDossierPatch(RawDossierPatch):
    """Send only the confirmed text to the normal moderation queue."""

    proof: Proof
    notification_recipients: NotificationRecipients = None
    basis_post_id: RecipientId | None = None
    post_urls: list[UrlText] = Field(default_factory=list, max_length=MAX_POST_BATCH)
    post_type: Literal["solo", "co_role"] = "solo"


def _signature(proof):
    """Authenticate the diff the server returned to the player."""
    key = hmac.digest(b"ShinobiWaySectionPreview/v1", os.environ["TELEGRAM_BOT_TOKEN"].encode(), "sha256")
    return hmac.digest(key, proof.encode(), "sha256").hex()


def _signed_preview(changes, proof, *, scope=""):
    """Return the preview rows with a proof specific to this application."""
    return {"changes": changes, "proof": f"{proof}.{_signature(scope + proof)}"}


def _verified_proof(token, *, scope=""):
    """Recover the service proof from a matching browser preview signature."""
    proof, signature = token.split(".")
    if not hmac.compare_digest(signature, _signature(scope + proof)):
        raise HTTPException(409, "Проверь изменения ещё раз перед отправкой.", headers=PRIVATE)
    return proof


async def _active_character(services, telegram_id):
    """Resolve the character from verified session identity."""
    current = await _current(services, telegram_id)
    if current is None:
        raise HTTPException(409, "У тебя пока нет активного персонажа.", headers=PRIVATE)
    return current.character_id


def _invalid_fields(failure):
    """Preserve field-level messages for the corresponding controls."""
    return HTTPException(422, {"message": failure.public_message, "fields": failure.fields}, headers=PRIVATE)


async def review_recipient_options(services, telegram_id, character_id, *, administrative=False):
    """Return display names and roles for the notification picker."""
    rows = await services.dossier_changes.notification_recipients(
        telegram_id=telegram_id, character_id=character_id, administrative=administrative
    )
    options = []
    for row in rows:
        name = " ".join(part for part in (row["first_name"], row["last_name"]) if part)
        username = f"@{row['username']}" if row["username"] else ""
        options.append(
            {
                "id": str(row["user_id"]),
                "name": name or username or "Администратор",
                "username": username if name else "",
                "role": "Суперадминистратор" if row["is_superadmin"] else "Администратор деревни",
                "default": row["is_default"],
            }
        )
    return {"recipients": options}


@router.get("/notification-recipients")
async def notification_recipients(
    request: Request, response: Response, telegram_id: PlayerIdentity, character_id: CharacterId
):
    """List notification candidates for the active owned dossier."""
    response.headers.update(PRIVATE)
    services = _services(request)
    current = await _active_character(services, telegram_id)
    if str(current) != character_id:
        raise HTTPException(409, "Активный персонаж изменился. Открой его досье.", headers=PRIVATE)
    return await review_recipient_options(services, telegram_id, current)


@router.get("/sections/{section}/edit")
async def section_edit(request: Request, response: Response, telegram_id: PlayerIdentity, section: Section):
    """Load the current values of one section for direct editing."""
    response.headers.update(PRIVATE)
    services = _services(request)
    character_id = await _active_character(services, telegram_id)
    return await services.dossier_changes.player_section(
        telegram_id=telegram_id,
        character_id=character_id,
        section=section,
    )


@router.get("/catalog/{kind}")
async def catalog_suggestions(
    request: Request,
    response: Response,
    telegram_id: PlayerIdentity,
    kind: Catalog,
    q: Annotated[str, Query(min_length=1, max_length=100)],
):
    """Find selectable records for this character."""
    response.headers.update(PRIVATE)
    services = _services(request)
    character_id = await _active_character(services, telegram_id)
    return {
        "matches": await services.dossier_changes.player_catalog(
            telegram_id=telegram_id,
            character_id=character_id,
            kind=kind,
            query=q,
        )
    }


@router.post("/sections/{section}/preview")
async def section_preview(request: Request, response: Response, telegram_id: PlayerIdentity, section: Section):
    """Check input and return the exact differences to be sent for review."""
    response.headers.update(PRIVATE)
    patch = await _body(request, SectionPatch)
    try:
        changes, proof = await _services(request).dossier_changes.preview_player_section(
            telegram_id=telegram_id,
            edit=patch.edit(section),
        )
    except SectionFieldError as failure:
        raise _invalid_fields(failure) from None
    return _signed_preview(changes, proof)


@router.post("/sections/{section}/submit")
async def section_submit(request: Request, response: Response, telegram_id: PlayerIdentity, section: Section):
    """Send the confirmed proposal to the existing moderation queue."""
    response.headers.update(PRIVATE)
    patch = await _body(request, ReviewedSectionPatch)
    proof = _verified_proof(patch.proof)
    try:
        item = await _services(request).dossier_changes.submit_player_section(
            telegram_id=telegram_id,
            edit=patch.edit(section),
            proof=proof,
            recipient_user_ids=recipient_ids(patch.notification_recipients),
        )
    except SectionFieldError as failure:
        raise _invalid_fields(failure) from None
    return {"request": _summary(item)}


@router.post("/dossier/changes/preview")
async def dossier_changes_preview(request: Request, response: Response, telegram_id: PlayerIdentity):
    """Preview several form edits as one dossier proposal."""
    response.headers.update(PRIVATE)
    patch = await read_json_model(request, DossierPatch, maximum=1_600_000, invalid="Проверь поля заявки.")
    try:
        changes, proof = await _services(request).dossier_changes.preview_player_dossier(
            telegram_id=telegram_id, edit=patch.edit()
        )
    except SectionFieldError as failure:
        raise _invalid_fields(failure) from None
    return _signed_preview(changes, proof)


@router.post("/dossier/changes/submit")
async def dossier_changes_submit(request: Request, response: Response, telegram_id: PlayerIdentity):
    """Send one form proposal for all selected sections."""
    response.headers.update(PRIVATE)
    patch = await read_json_model(request, ReviewedDossierPatch, maximum=1_600_000, invalid="Проверь поля заявки.")
    try:
        item = await _services(request).dossier_changes.submit_player_dossier(
            telegram_id=telegram_id,
            edit=patch.edit(),
            proof=_verified_proof(patch.proof),
            recipient_user_ids=recipient_ids(patch.notification_recipients),
            basis_post_id=int(patch.basis_post_id) if patch.basis_post_id is not None else None,
            post_urls=patch.post_urls,
            post_type=patch.post_type,
        )
    except SectionFieldError as failure:
        raise _invalid_fields(failure) from None
    return {"request": _summary(item)}


@router.get("/dossier/post-sources")
async def dossier_post_sources(
    request: Request,
    response: Response,
    telegram_id: PlayerIdentity,
    before: Annotated[int, Query(gt=0, lt=2**63)] | None = None,
):
    """Return the active character's approved posts as optional request sources."""
    response.headers.update(PRIVATE)
    services = _services(request)
    character_id = await _active_character(services, telegram_id)
    rows = await services.dossier_changes.player_post_sources(
        telegram_id=telegram_id,
        character_id=character_id,
        before=before,
    )
    page = rows[:20]
    return {
        "items": [
            {
                "id": str(row["post_id"]),
                "url": row["url"],
                "posted_at": row["posted_at"],
                "purpose": POST_PURPOSES.get((row["snapshot"] or {}).get("post_purpose")),
            }
            for row in page
        ],
        "next_before": str(page[-1]["post_id"]) if len(rows) > len(page) else None,
    }


@router.get("/dossier/raw")
async def dossier_raw(request: Request, response: Response, telegram_id: PlayerIdentity, section: RawScope = "all"):
    """Open the current printable dossier or one standard section as text."""
    response.headers.update(PRIVATE)
    services = _services(request)
    character_id = await _active_character(services, telegram_id)
    dossier = await services.character_queries.get_dossier(telegram_id=telegram_id, character_id=character_id)
    if dossier.status != "active" or not await _is_current(services, telegram_id, character_id):
        raise HTTPException(409, "Активный персонаж изменился. Открой его досье.", headers=PRIVATE)
    return raw_editor_payload(dossier, section)


def raw_editor_payload(dossier, section):
    """Return a bounded editable export and its revision for an authorized dossier."""
    text = raw_dossier_text(dossier.sections, section)
    if len(text) > MAX_RAW_CHARS or len(text.splitlines()) > MAX_RAW_LINES:
        message = (
            "Текст слишком большой. Открой отдельный раздел." if section == "all" else "Текст раздела слишком большой."
        )
        raise HTTPException(422, message, headers=PRIVATE)
    return {
        "character_id": str(dossier.character_id),
        "revision": raw_dossier_revision(text, dossier.sections, section),
        "text": text,
    }


@router.post("/dossier/raw/preview")
async def dossier_raw_preview(request: Request, response: Response, telegram_id: PlayerIdentity):
    """Validate raw text and compare only against the opened export snapshot."""
    response.headers.update(PRIVATE)
    patch = await read_json_model(request, RawDossierPatch, maximum=1_600_000, invalid="Проверь текст досье.")
    comparison = await _services(request).dossier_changes.preview_target(
        telegram_id=telegram_id,
        character_id=int(patch.character_id),
        text=patch.text,
        player_export=patch.compare_export(),
    )
    return _signed_preview(comparison["display_changes"] if comparison["changes"] else [], comparison["proof"])


@router.post("/dossier/raw/submit")
async def dossier_raw_submit(request: Request, response: Response, telegram_id: PlayerIdentity):
    """Submit the reviewed text using the same workflow as the Telegram bot."""
    response.headers.update(PRIVATE)
    patch = await read_json_model(request, ReviewedRawDossierPatch, maximum=1_600_000, invalid="Проверь текст досье.")
    item = await _services(request).dossier_changes.submit_target(
        telegram_id=telegram_id,
        character_id=int(patch.character_id),
        text=patch.text,
        player_export=patch.compare_export(),
        proof=_verified_proof(patch.proof),
        reason=patch.reason or "Правки в текстовом редакторе досье",
        submission_key=patch.submission_key,
        recipient_user_ids=recipient_ids(patch.notification_recipients),
        basis_post_id=int(patch.basis_post_id) if patch.basis_post_id is not None else None,
        post_urls=patch.post_urls,
        post_type=patch.post_type,
    )
    return {"request": _summary(item)}
