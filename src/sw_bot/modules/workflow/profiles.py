"""Profile field permissions and lossless PostgreSQL-compatible validation."""

from copy import deepcopy
from decimal import Decimal, InvalidOperation

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.application.identity import Actor
from sw_bot.messages import text as copy_text
from sw_bot.modules.characters.profile_links import normalize_origin_post_urls, normalize_questionnaire_url
from sw_bot.modules.dossiers.contracts import DossierSnapshot
from sw_bot.modules.economy.effect_handlers.validation import positive_id
from sw_bot.modules.missions.approval import normalize_review
from sw_bot.modules.workflow.access import WorkflowRow
from sw_bot.shared.errors.common import AccessDeniedError

PLAYER_PROFILE_FIELDS = frozenset({"name", "age", "height_cm", "weight_kg", "questionnaire_url", "origin_post_urls"})
ADMIN_PROFILE_FIELDS = frozenset({"rank_id", "clan_id", "status"})

PROFILE_SNAPSHOT_FIELDS = (
    "name",
    "age",
    "height_cm",
    "weight_kg",
    "village_id",
    "rank_id",
    "clan_id",
    "status",
    "biography",
    "questionnaire_url",
    "origin_post_urls",
    "notes",
)
PROFILE_DECIMALS = {"height_cm", "weight_kg"}


def profile_snapshot(character, changes):
    """Build and validate the complete review snapshot for either transport."""
    snapshot = {field: character[field] for field in PROFILE_SNAPSHOT_FIELDS}
    snapshot.update(changes)
    validate_profile(snapshot, single_origin_post="origin_post_urls" in changes)
    return snapshot


def player_profile_candidate(character, profile_version, changes):
    """Require the displayed profile revision and return the normalized field changes."""
    if character["profile_version"] != profile_version:
        raise ConflictError("Профиль уже изменился. Обнови данные персонажа и проверь правки заново.")
    numeric = {
        key: value.replace(",", ".")
        for key, value in changes.items()
        if key in PROFILE_DECIMALS and isinstance(value, str)
    }
    snapshot = profile_snapshot(character, {**changes, **numeric})
    differences = {}
    for key in changes:
        before, after = character[key], snapshot[key]
        if key in PROFILE_DECIMALS:
            before = Decimal(str(before)) if before is not None else None
            after = Decimal(str(after)) if after is not None else None
            snapshot[key] = after
        if before != after:
            differences[key] = (before, after)
    if not differences:
        raise ApplicationValidationError("В заявке нет изменений.")
    return snapshot, differences


def check_player_fields(changes):
    """Apply the player field allowlist even to a privileged account using this surface."""
    if not isinstance(changes, dict) or not changes or set(changes) - PLAYER_PROFILE_FIELDS:
        raise ApplicationValidationError(copy_text("workflow.submissions.RequestSubmissions._submit_profile.text_01"))


def validate_profile(profile: WorkflowRow, *, single_origin_post: bool = False) -> None:
    """Reject values that PostgreSQL would round, truncate or reject."""
    if "questionnaire_url" in profile:
        profile["questionnaire_url"] = normalize_questionnaire_url(profile["questionnaire_url"])
    if "origin_post_urls" in profile:
        profile["origin_post_urls"] = normalize_origin_post_urls(
            profile["origin_post_urls"],
            required=single_origin_post,
            single=single_origin_post,
        )
    try:
        if not isinstance(profile.get("name"), str) or not profile["name"].strip() or len(profile["name"]) > 256:
            raise ValueError("name")
        # Exact integers exclude booleans and numeric subclasses from a persisted profile.
        # pylint: disable-next=unidiomatic-typecheck
        if profile.get("age") is not None and (
            not isinstance(profile["age"], int) or isinstance(profile["age"], bool) or not 0 <= profile["age"] < 2**31
        ):
            raise ValueError("age")
        for field, scale in (("height_cm", 2), ("weight_kg", 3)):
            if profile.get(field) is not None:
                number = Decimal(str(profile[field]))
                if (
                    not number.is_finite()
                    or number <= 0
                    or number >= 10000
                    or (number != number.quantize(Decimal(1).scaleb(-scale)))
                ):
                    raise ValueError(field)
        if profile.get("status") not in {"active", "dead", "archived"}:
            raise ValueError("status")
        for field in ("village_id", "rank_id", "clan_id"):
            if profile.get(field) is not None:
                positive_id(profile[field])
    except (ValueError, InvalidOperation, TypeError) as exc:
        raise ApplicationValidationError(copy_text("workflow.profiles.validate_profile.text_01")) from exc


def validate_review_snapshot(
    actor: Actor, request: WorkflowRow, submitted: WorkflowRow, candidate: WorkflowRow
) -> WorkflowRow:
    """Allow reviewed profile corrections while preserving immutable request identity."""
    if request["request_type"] == "mission":
        return normalize_review(submitted, candidate)
    if request["request_type"] != "character_profile":
        if candidate != submitted:
            raise ApplicationValidationError(copy_text("workflow.profiles.validate_review_snapshot.text_01"))
        return deepcopy(candidate)
    if request["subject_character_id"] is None:
        try:
            return DossierSnapshot.from_dict(candidate).to_dict()
        except ValueError as exc:
            raise ApplicationValidationError(str(exc)) from exc
    if isinstance(candidate, dict):
        candidate = {
            **{key: submitted[key] for key in ("questionnaire_url", "origin_post_urls") if key in submitted},
            **candidate,
        }
    if not isinstance(candidate, dict) or set(candidate) != set(submitted):
        raise ApplicationValidationError(copy_text("workflow.profiles.validate_review_snapshot.text_02"))
    changed = {key for key in candidate if candidate[key] != submitted[key]}
    if changed - (PLAYER_PROFILE_FIELDS | ADMIN_PROFILE_FIELDS | {"village_id"}):
        raise ApplicationValidationError(copy_text("workflow.profiles.validate_review_snapshot.text_03"))
    if "village_id" in changed and not actor.is_superadmin:
        raise AccessDeniedError(request["request_id"], "village_transfer")
    validate_profile(candidate, single_origin_post="origin_post_urls" in changed)
    return deepcopy(candidate)
