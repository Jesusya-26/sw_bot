"""Resolve current registration permission from immutable requests, never a user flag."""

from dataclasses import dataclass, field, fields

import sqlalchemy as sa
from sqlalchemy.sql.functions import count

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.database import models as db
from sw_bot.messages import text as copy_text
from sw_bot.modules.characters.profile_links import normalize_origin_post_urls, normalize_questionnaire_url
from sw_bot.modules.workflow.storage import one


@dataclass(frozen=True)
class RegistrationState:
    """Describe the latest registration attempt and its still unused entitlement."""

    state: str
    request_id: int | None = None
    village_id: int | None = None
    village_name: str | None = None
    clan_id: int | None = None
    clan_name: str | None = None
    clanless_bonus_kind: str | None = None
    questionnaire_url: str | None = None
    origin_post_urls: list[str] = field(default_factory=list)
    decision_comment: str | None = None


# pylint: disable-next=too-many-arguments
def normalize_registration(
    *, village_id, questionnaire_url, origin_post_urls, clan_id=None, clanless_bonus_kind=None, legacy=False
):
    """Validate the requested origin without inferring or granting gameplay bonuses."""
    from sw_bot.modules.economy.effects import positive_id  # pylint: disable=import-outside-toplevel

    positive_id(village_id)
    if clan_id is not None:
        positive_id(clan_id)
    if (
        (clanless_bonus_kind is not None and not isinstance(clanless_bonus_kind, str))
        or clanless_bonus_kind not in {None, "stats", "genome", "talent"}
        or clan_id is not None
        and clanless_bonus_kind is not None
    ):
        raise ApplicationValidationError(copy_text("registration.access.normalize_registration.text_01"))
    return {
        "village_id": village_id,
        "clan_id": clan_id,
        "clanless_bonus_kind": clanless_bonus_kind,
        "questionnaire_url": normalize_questionnaire_url(questionnaire_url, required=True),
        "origin_post_urls": normalize_origin_post_urls(
            origin_post_urls,
            required=not legacy or clan_id is not None or clanless_bonus_kind is not None,
            single=not legacy,
        ),
    }


async def load_registration_state(connection, owner_user_id: int) -> RegistrationState:
    """A newer pending or rejected attempt supersedes an earlier unused approval."""
    row = (
        (
            await connection.execute(
                sa.select(
                    db.Request.request_id,
                    db.Request.status,
                    db.Request.decision_comment,
                    db.CharacterRegistrationRequestDetail.village_id,
                    db.CharacterRegistrationRequestDetail.clan_id,
                    db.CharacterRegistrationRequestDetail.clanless_bonus_kind,
                    db.CharacterRegistrationRequestDetail.questionnaire_url,
                    db.CharacterRegistrationRequestDetail.origin_post_urls,
                    db.Village.name.label("village_name"),
                    db.Clan.name.label("clan_name"),
                )
                .join(
                    db.CharacterRegistrationRequestDetail,
                    db.CharacterRegistrationRequestDetail.request_id == db.Request.request_id,
                )
                .join(db.Village, db.Village.village_id == db.CharacterRegistrationRequestDetail.village_id)
                .outerjoin(db.Clan, db.Clan.clan_id == db.CharacterRegistrationRequestDetail.clan_id)
                .where(
                    db.Request.submitter_user_id == owner_user_id, db.Request.request_type == "character_registration"
                )
                .order_by(db.Request.request_id.desc())
                .limit(1)
            )
        )
        .mappings()
        .first()
    )
    if row is None:
        return RegistrationState("needs_registration")
    consumed = await one(connection, db.Character, db.Character.registration_request_id == row["request_id"])
    state = (
        "pending"
        if row["status"] == "pending"
        else "approved" if row["status"] == "approved" and consumed is None else "needs_registration"
    )
    return RegistrationState(
        state, **{entry.name: row[entry.name] for entry in fields(RegistrationState) if entry.name != "state"}
    )


async def require_import_registration(
    connection, owner_user_id: int, registration_request_id: int | None = None
) -> RegistrationState:
    """Recheck the latest approved, unconsumed permission at every import boundary."""
    if registration_request_id is not None:
        from sw_bot.modules.economy.effects import positive_id  # pylint: disable=import-outside-toplevel

        positive_id(registration_request_id)
    state = await load_registration_state(connection, owner_user_id)
    if state.state != "approved" or registration_request_id is not None and state.request_id != registration_request_id:
        raise ApplicationValidationError(copy_text("registration.access.require_import_registration.text_01"))
    village = await one(connection, db.Village, db.Village.village_id == state.village_id)
    if village is None or village["status"] != "active":
        raise ApplicationValidationError(copy_text("registration.access.require_import_registration.text_02"))
    if state.clan_id is not None:
        clan = await one(connection, db.Clan, db.Clan.clan_id == state.clan_id)
        if clan is None:
            raise ApplicationValidationError(copy_text("registration.access.require_import_registration.text_03"))
    return state


async def registration_for_request(connection, request):
    """Only already submitted legacy imports may have no registration binding."""
    imported = await one(connection, db.DossierImport, db.DossierImport.request_id == request["request_id"])
    if imported is None:
        raise ApplicationValidationError(copy_text("registration.access.registration_for_request.text_01"))
    identifier = imported["registration_request_id"]
    return (
        None
        if identifier is None
        else await require_import_registration(connection, request["submitter_user_id"], identifier)
    )


def bind_registration_links(snapshot, registration: RegistrationState):
    """Use approved references when a dossier omits them, rejecting contradictory links."""
    from copy import deepcopy  # pylint: disable=import-outside-toplevel

    result = deepcopy(snapshot)
    profile = result["profile"]
    supplied = normalize_questionnaire_url(profile.get("questionnaire_url"))
    posts = normalize_origin_post_urls(profile.get("origin_post_urls"))
    approved_url = normalize_questionnaire_url(registration.questionnaire_url)
    approved_posts = normalize_origin_post_urls(registration.origin_post_urls)
    if (supplied is not None and supplied != approved_url) or (posts and posts != approved_posts):
        raise ApplicationValidationError(copy_text("registration.access.bind_registration_links.text_01"))
    profile["questionnaire_url"] = registration.questionnaire_url
    profile["origin_post_urls"] = list(registration.origin_post_urls)
    if not profile.get("village"):
        profile["village"] = registration.village_name
    if not profile.get("clan") and registration.clan_id is not None:
        profile["clan"] = registration.clan_name
    return result


def require_registration_references(registration: RegistrationState, *, village_id, clan_id):
    """Initial dossier scope and clan must match the administrator-approved origin."""
    if village_id != registration.village_id or clan_id != registration.clan_id:
        raise ApplicationValidationError(copy_text("registration.access.require_registration_references.text_01"))


async def require_existing_clan(connection, clan_id):
    """Allow any catalog origin in a dossier, regardless of village."""
    if clan_id is not None and await one(connection, db.Clan, db.Clan.clan_id == clan_id) is None:
        raise ApplicationValidationError(copy_text("registration.access.validate_registration_decision.text_06"))


async def require_clan_for_village(connection, clan_id, village_id):
    """Check that the chosen clan is global or belongs to the character's village."""
    if clan_id is None:
        return
    clan = await one(connection, db.Clan, db.Clan.clan_id == clan_id)
    if clan is None or clan["village_id"] not in {None, village_id}:
        raise ApplicationValidationError(copy_text("registration.clan_wrong_village"))


async def require_role_slot(connection, clan_id, *, lock=False):
    """Check role capacity and serialize placement when called from a decision."""
    if clan_id is None:
        return
    query = sa.select(db.Clan.name, db.Clan.role_capacity).where(
        db.Clan.clan_id == clan_id, db.Clan.role_capacity.is_not(None)
    )
    if lock:
        query = query.with_for_update()
    role = (await connection.execute(query)).mappings().one_or_none()
    if role is None:
        return
    occupied = (
        await connection.execute(
            sa.select(count())
            .select_from(db.Character)
            .where(db.Character.clan_id == clan_id, db.Character.status == "active")
        )
    ).scalar_one()
    if occupied >= role["role_capacity"]:
        raise ApplicationValidationError(copy_text("registration.role_full", name=role["name"]))


async def validate_registration_decision(connection, row, payload):
    """Validate only entry documents; registration never creates character effects."""
    detail = await one(
        connection,
        db.CharacterRegistrationRequestDetail,
        db.CharacterRegistrationRequestDetail.request_id == row["request_id"],
    )
    if detail is None:
        return ["Не найдены сведения об анкете и происхождении персонажа."]
    try:
        normalized = normalize_registration(
            **{key: value for key, value in detail.items() if key != "request_id"}, legacy=True
        )
    except ApplicationValidationError as exc:
        return [exc.public_message]
    issues = []
    if normalized != payload.get("snapshot") or normalized["village_id"] != row["subject_village_id"]:
        issues.append(copy_text("registration.access.validate_registration_decision.text_01"))
    if payload.get("effects") or payload.get("resolutions"):
        issues.append(copy_text("registration.access.validate_registration_decision.text_02"))
    latest = await load_registration_state(connection, row["submitter_user_id"])
    if latest.request_id != row["request_id"]:
        issues.append(copy_text("registration.access.validate_registration_decision.text_03"))
    active = await one(
        connection, db.Character, db.Character.user_id == row["submitter_user_id"], db.Character.status == "active"
    )
    if active is not None:
        issues.append(copy_text("dossiers.approval.apply_import.text_01"))
    village = await one(connection, db.Village, db.Village.village_id == normalized["village_id"])
    if village is None or village["status"] != "active":
        issues.append(copy_text("registration.access.validate_registration_decision.text_05"))
    if normalized["clan_id"] is not None:
        clan = await one(connection, db.Clan, db.Clan.clan_id == normalized["clan_id"])
        if clan is None:
            issues.append(copy_text("registration.access.validate_registration_decision.text_06"))
        try:
            await require_role_slot(connection, normalized["clan_id"])
        except ApplicationValidationError as exc:
            issues.append(exc.public_message)
    return issues
