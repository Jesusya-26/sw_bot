"""Read and submit the player's own requests in the Mini App."""

from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Path, Query, Request, Response
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, field_validator

from sw_bot.interfaces.http.player_access import PlayerIdentity
from sw_bot.interfaces.http.web_http import PRIVATE, read_json_model
from sw_bot.modules.characters.profile_links import MAX_NEW_ORIGIN_POSTS
from sw_bot.modules.dossiers.editing import LABELS
from sw_bot.modules.workflow.contracts import MAX_POST_BATCH, POST_PURPOSES, RequestDTO

router = APIRouter(prefix="/app/player", include_in_schema=False)
PAGE_SIZE = 12
MAX_REQUEST_BYTES = 48_000
Status = Literal["pending", "approved", "rejected", "cancelled"]
Offset = Annotated[int, Query(ge=0, lt=2**31)]
RequestId = Annotated[int, Path(gt=0, lt=2**63)]
CharacterId = Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{0,18}$")]
UrlText = Annotated[str, StringConstraints(max_length=1024, pattern=r"^[^\x00]*$")]
SubmissionKey = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=96)]
DecimalText = Annotated[str, StringConstraints(min_length=1, max_length=32)] | int | float
PROFILE_FIELDS = ("name", "age", "height_cm", "weight_kg", "questionnaire_url", "origin_post_urls")
DETAIL_FIELDS = {
    "post": (
        ("url", "Ссылка на пост"),
        ("post_type", "Вид поста"),
        ("post_purpose", "Цель"),
        ("posted_at", "Дата поста"),
    ),
    "mission": (("report", "Отчёт"), ("post_url", "Ссылка на пост")),
}
POST_TYPES = {"solo": "Соло", "co_role": "Соролевая игра"}


class ProfileChanges(BaseModel):
    """Limit the browser to the usual editable player fields and bounded values."""

    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    name: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256, pattern=r"^[^\x00]*$")]
        | None
    ) = None
    age: Annotated[int, Field(ge=0, lt=2**31)] | None = None
    height_cm: DecimalText | None = None
    weight_kg: DecimalText | None = None
    questionnaire_url: UrlText | None = None
    origin_post_urls: list[UrlText] = Field(default_factory=list, max_length=MAX_NEW_ORIGIN_POSTS)


class PlayerCommand(BaseModel):
    """Bind a submission to a lossless character ID and one browser draft."""

    model_config = ConfigDict(extra="forbid", strict=True)
    character_id: CharacterId
    submission_key: SubmissionKey

    @field_validator("character_id")
    @classmethod
    def validate_character_id(cls, value):
        """Reject identifiers outside the database's signed integer width."""
        if int(value) >= 2**63:
            raise ValueError("Недопустимый номер персонажа.")
        return value


RecipientId = Annotated[CharacterId, AfterValidator(PlayerCommand.validate_character_id)]
NotificationRecipients = Annotated[list[RecipientId], Field(min_length=1, max_length=100)] | None


def recipient_ids(values: NotificationRecipients) -> list[int] | None:
    """Normalize explicit notification choices for stable retries."""
    return None if values is None else sorted({int(value) for value in values})


class ProfileCommand(PlayerCommand):
    """Accept a patch against the displayed character revision."""

    profile_version: Annotated[int, Field(ge=1, lt=2**63)]
    changes: ProfileChanges

    def arguments(self):
        """Pass exactly the fields present in the browser patch."""
        return {
            "character_id": int(self.character_id),
            "profile_version": self.profile_version,
            "changes": self.changes.model_dump(exclude_unset=True),
        }


class ProfileSubmission(ProfileCommand):
    """Submit the profile with an optional explicit notification roster."""

    notification_recipients: NotificationRecipients = None


class PostCommand(PlayerCommand):
    """Submit an ordinary post URL with its type and an optional note."""

    url: UrlText
    post_type: Literal["solo", "co_role"]
    comment: Annotated[str, StringConstraints(strip_whitespace=True, max_length=8000, pattern=r"^[^\x00]*$")] | None = (
        None
    )


class PostBatchCommand(PlayerCommand):
    """Accept one bounded set of links with shared optional context."""

    urls: list[UrlText] = Field(min_length=1, max_length=MAX_POST_BATCH)
    post_type: Literal["solo", "co_role"]
    purpose: str | None = None
    comment: Annotated[str, StringConstraints(strip_whitespace=True, max_length=8000, pattern=r"^[^\x00]*$")] | None = (
        None
    )


def _workflow(request):
    """Use the same requests service as the Telegram bot."""
    return request.app.state.runtime.services.workflow


async def _body(request, model):
    """Read a bounded JSON form and report invalid entries without echoing input."""
    return await read_json_model(request, model, maximum=MAX_REQUEST_BYTES, invalid="Проверь поля заявки.")


def _summary(item: RequestDTO) -> dict:
    """Expose the request header fields needed by the player."""
    return {
        "id": str(item.request_id),
        "type": item.request_type,
        "status": item.status,
        "description": item.description or "",
        "created_at": item.created_at,
        **({"reviewer_comment": item.review_note} if item.review_note else {}),
    }


def _detail(item: RequestDTO) -> list[dict]:
    """Project a small, explicit set of submitted values for an owned subject."""
    payload = item.payload
    if item.request_type == "manual_adjustment" and payload.get("player_section_changes"):
        details = []
        if basis := payload.get("basis_url"):
            details.append({"label": "Пост-основание", "value": basis})
        if links := payload.get("post_urls"):
            details.append({"label": "Новые посты", "value": links})
        return details + [
            {
                "label": change["label"],
                "value": f"{change['before']} → {change['after']}",
                "before": change["before"],
                "after": change["after"],
            }
            for change in payload["player_section_changes"]
        ]
    fields = DETAIL_FIELDS.get(item.request_type, ())
    if item.request_type == "post" and len(payload.get("post_urls", ())) > 1:
        fields = (("post_urls", "Ссылки на посты"), *fields[1:])
    if item.request_type in {"character_profile", "character_registration"}:
        payload = payload.get("profile", payload)
        fields = tuple((field, _profile_label(field)) for field in PROFILE_FIELDS)
    result = []
    for field, label in fields:
        value = payload.get(field)
        if value is None or value == "" or value == []:
            continue
        if field == "post_type":
            value = POST_TYPES.get(value, value)
        if field == "post_purpose":
            value = POST_PURPOSES.get(value, value)
        result.append({"field": field, "label": label, "value": value})
    return result


@router.get("/requests")
async def list_requests(
    request: Request,
    response: Response,
    telegram_id: PlayerIdentity,
    *,
    status: Status | None = None,
    offset: Offset = 0,
) -> dict:
    """Page through the authenticated player's own submissions."""
    response.headers.update(PRIVATE)
    rows = await _workflow(request).queries.list_my_requests(
        telegram_id=telegram_id,
        status=status,
        limit=PAGE_SIZE + 1,
        offset=offset,
        player_workspace=True,
    )
    return {
        "items": [_summary(item) for item in rows[:PAGE_SIZE]],
        "next_offset": offset + PAGE_SIZE if len(rows) > PAGE_SIZE else None,
    }


@router.get("/requests/{request_id}")
async def request_detail(
    request: Request, response: Response, telegram_id: PlayerIdentity, request_id: RequestId
) -> dict:
    """Read one owned request without exposing reviewer drafts or other characters' data."""
    response.headers.update(PRIVATE)
    item, own_subject = await _workflow(request).queries.get_my_request(telegram_id=telegram_id, request_id=request_id)
    return {**_summary(item), "details": _detail(item) if own_subject else []}


def _profile_label(field):
    """Use the same field label when presenting preview and request details."""
    return "Имя персонажа" if field == "name" else LABELS[field]


def _display(value):
    """Keep the precision of profile measurements when serializing changes."""
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    return value


@router.post("/profile/preview")
async def profile_preview(request: Request, response: Response, telegram_id: PlayerIdentity) -> dict:
    """Validate an edit and show the values the current revision would change."""
    response.headers.update(PRIVATE)
    command = await _body(request, ProfileCommand)
    differences = await _workflow(request).submissions.preview_player_profile(
        telegram_id=telegram_id, **command.arguments()
    )
    return profile_preview_result(command, differences)


def profile_preview_result(command, differences):
    """Render the same field labels and exact values in both dossier editors."""
    return {
        "character_id": command.character_id,
        "profile_version": command.profile_version,
        "changes": [
            {
                "field": field,
                "label": _profile_label(field),
                "before": _display(differences[field][0]),
                "after": _display(differences[field][1]),
            }
            for field in PROFILE_FIELDS
            if field in differences
        ],
    }


@router.post("/profile/submit")
async def profile_submit(request: Request, response: Response, telegram_id: PlayerIdentity) -> dict:
    """Submit a profile patch once, then return the same request for a valid retry."""
    response.headers.update(PRIVATE)
    command = await _body(request, ProfileSubmission)
    item = await _workflow(request).submissions.submit_player_profile(
        telegram_id=telegram_id,
        submission_key=command.submission_key,
        recipient_user_ids=recipient_ids(command.notification_recipients),
        **command.arguments(),
    )
    return _summary(item)


@router.post("/requests/post")
async def post_submit(request: Request, response: Response, telegram_id: PlayerIdentity) -> dict:
    """Send a normal post submission to the existing review workflow."""
    response.headers.update(PRIVATE)
    command = await _body(request, PostCommand)
    item = await _workflow(request).submissions.submit_player_post(
        telegram_id=telegram_id,
        character_id=int(command.character_id),
        submission_key=command.submission_key,
        url=command.url,
        post_type=command.post_type,
        comment=command.comment,
    )
    return _summary(item)


@router.post("/requests/posts")
async def submit_posts(request: Request, response: Response, telegram_id: PlayerIdentity) -> dict:
    """Queue every link or leave the batch unsent if any link is invalid."""
    response.headers.update(PRIVATE)
    command = await _body(request, PostBatchCommand)
    item = await _workflow(request).submissions.submit_player_posts(
        telegram_id=telegram_id,
        character_id=int(command.character_id),
        urls=command.urls,
        submission_key=command.submission_key,
        post_type=command.post_type,
        purpose=command.purpose,
        comment=command.comment,
    )
    return {"request": _summary(item)}
