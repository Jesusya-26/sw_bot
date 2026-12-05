"""Apply reviewed decisions and ordered effects on one caller-owned transaction."""

from collections.abc import Mapping
from copy import deepcopy
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection

from sw_bot.application.character_access import require_character_access
from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.application.identity import Actor
from sw_bot.database import models as m
from sw_bot.messages import text as copy_text
from sw_bot.modules.dossiers.approval import apply_import, validate_import
from sw_bot.modules.economy.effect_handlers.contracts import Effect, EffectChange, EffectContext
from sw_bot.modules.economy.effect_handlers.registry import EFFECT_HANDLERS
from sw_bot.modules.economy.effects import normalize_effects
from sw_bot.modules.inventory.changes_validation import (
    raise_inventory_integrity_error,
    validate_inventory_projection,
    validate_persisted_inventory,
)
from sw_bot.modules.missions.approval import apply_mission, validate_mission_decision
from sw_bot.modules.registration.access import (
    require_clan_for_village,
    require_role_slot,
    validate_registration_decision,
)
from sw_bot.modules.workflow.contracts import normalize_post_batch, normalize_post_url, post_links
from sw_bot.modules.workflow.profiles import PLAYER_PROFILE_FIELDS, validate_profile
from sw_bot.modules.workflow.storage import accepted_post_identities, add, one, utcnow
from sw_bot.modules.workflow.target_dossier import target_game_proof
from sw_bot.modules.workflow.target_puppets import apply_target_puppets, target_puppets_current


async def _profile_issues(connection, actor, row, snapshot):
    """Check that the reviewed profile still applies to the current character."""
    character = await one(connection, m.Character, m.Character.character_id == row["subject_character_id"])
    issues = []
    if character["profile_version"] != snapshot["expected_profile_version"]:
        issues.append(copy_text("workflow.apply.validate_decision.text_01"))
    if character["village_id"] != snapshot["village_id"] and not actor.is_superadmin:
        issues.append(copy_text("workflow.apply.validate_decision.text_02"))
    if character["clan_id"] != snapshot["clan_id"]:
        try:
            await require_clan_for_village(connection, snapshot["clan_id"], snapshot["village_id"])
        except ApplicationValidationError as exc:
            issues.append(exc.public_message)
    if snapshot["status"] == "active":
        if _enters_affiliation(character, snapshot):
            try:
                await require_role_slot(connection, snapshot["clan_id"])
            except ApplicationValidationError as exc:
                issues.append(exc.public_message)
        another = (
            await connection.execute(
                sa.select(m.Character.character_id)
                .where(
                    m.Character.user_id == character["user_id"],
                    m.Character.status == "active",
                    m.Character.character_id != character["character_id"],
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if another is not None:
            issues.append(copy_text("workflow.apply.validate_decision.text_03"))
    return issues


def _enters_affiliation(character, snapshot):
    """Detect when an active character starts occupying a place in an origin."""
    return snapshot["status"] == "active" and (
        snapshot["clan_id"] != character["clan_id"] or character["status"] != "active"
    )


async def _target_profile_issues(connection, row, snapshot):
    """Validate ownership and optimistic version for a dossier target."""
    character = await one(connection, m.Character, m.Character.character_id == row["subject_character_id"])
    expected_owner = snapshot.get("target_owner_user_id", row["submitter_user_id"])
    if character is None or character["status"] != "active" or character["user_id"] != expected_owner:
        return [copy_text("changes.target.review_stale")]
    if snapshot.get("target_puppets") and not await target_puppets_current(
        connection, expected_owner, snapshot["target_puppets"]
    ):
        return [copy_text("changes.target.review_stale")]
    if not snapshot.get("target_profile"):
        return []
    if character["profile_version"] != snapshot["expected_profile_version"]:
        return [copy_text("workflow.apply.validate_decision.text_01")]
    values = {key: change["after"] for key, change in snapshot["target_profile"].items()}
    if values.keys() - PLAYER_PROFILE_FIELDS:
        return ["В заявке есть недоступные игроку поля профиля."]
    validate_profile({**character, **values}, single_origin_post="origin_post_urls" in values)
    return []


async def _subject_issues(connection, actor, row, payload):
    """Dispatch the subject-specific validation before checking shared effects."""
    request_type = row["request_type"]
    if request_type == "character_registration":
        return await validate_registration_decision(connection, row, payload)
    if request_type == "character_profile":
        if row["subject_character_id"] is None:
            return await validate_import(connection, actor, row, payload)
        return await _profile_issues(connection, actor, row, payload["snapshot"])
    if request_type == "mission":
        return await validate_mission_decision(connection, actor, row, payload)
    if request_type == "manual_adjustment" and payload["snapshot"].get("target_dossier"):
        return await _target_profile_issues(connection, row, payload["snapshot"])
    if request_type in {"manual_adjustment", "post"}:
        return []
    return [copy_text("workflow.apply.validate_decision.text_04")]


async def validate_decision(
    connection: AsyncConnection, actor: Actor, row: Mapping[str, Any], payload: Mapping[str, Any]
) -> list[str]:
    """Collect state conflicts before an administrator confirms a decision."""
    issues = list(await _subject_issues(connection, actor, row, payload))
    snapshot = payload["snapshot"]
    if row["request_type"] in {"manual_adjustment", "post"} and (links := post_links(snapshot)):
        try:
            normalized = normalize_post_batch(links, snapshot["post_type"])
            if set(normalized) & await accepted_post_identities(connection, row["subject_character_id"]):
                issues.append("Один из постов заявки уже зарегистрирован у персонажа.")
        except ApplicationValidationError as exc:
            issues.append(exc.public_message)
    try:
        effects = payload.get("effects", [])
        expected = payload["snapshot"].get("target_game_proof")
        if expected is None:
            await inspect_effects(connection, actor, effects)
        else:
            changes = await preview_effects(connection, actor, effects)
            if await target_game_proof(connection, changes) != expected:
                issues.append(copy_text("changes.target.review_stale"))
    except (ApplicationValidationError, ConflictError) as exc:
        issues.append(exc.public_message)
    return issues


async def apply_decision(
    connection: AsyncConnection, actor: Actor, row: Mapping[str, Any], payload: Mapping[str, Any]
) -> None:
    """Persist the subject and all effects within the decision transaction."""
    issues = await validate_decision(connection, actor, row, payload)
    if issues:
        raise ConflictError("\n".join(issues))
    snapshot = payload["snapshot"]
    if row["request_type"] == "character_profile" and row["subject_character_id"] is None:
        await apply_import(
            connection,
            actor,
            row,
            snapshot,
            payload["resolutions"],
            clan_correction=payload.get("registration_clan_correction"),
        )
    elif row["request_type"] == "character_profile":
        character_id = row["subject_character_id"]
        character = await one(connection, m.Character, m.Character.character_id == character_id, lock=True)
        if character["profile_version"] != snapshot["expected_profile_version"]:
            raise ConflictError(copy_text("workflow.apply.validate_decision.text_01"))
        if _enters_affiliation(character, snapshot):
            await require_role_slot(connection, snapshot["clan_id"], lock=True)
        values = {
            key: snapshot[key]
            for key in (
                "name",
                "age",
                "height_cm",
                "weight_kg",
                "village_id",
                "rank_id",
                "clan_id",
                "status",
                "biography",
                "notes",
            )
        }
        values.update(
            questionnaire_url=snapshot.get("questionnaire_url", character["questionnaire_url"]),
            origin_post_urls=snapshot.get("origin_post_urls", character["origin_post_urls"]),
            is_active=values["status"] == "active",
            profile_version=character["profile_version"] + 1,
            updated_at=utcnow(),
        )
        await connection.execute(
            sa.update(m.Character).where(m.Character.character_id == character_id).values(**values)
        )
    elif row["request_type"] == "manual_adjustment" and snapshot.get("target_profile"):
        values = {key: change["after"] for key, change in snapshot["target_profile"].items()}
        result = await connection.execute(
            sa.update(m.Character)
            .where(
                m.Character.character_id == row["subject_character_id"],
                m.Character.profile_version == snapshot["expected_profile_version"],
                m.Character.status == "active",
                m.Character.user_id == snapshot.get("target_owner_user_id", row["submitter_user_id"]),
            )
            .values(**values, profile_version=m.Character.profile_version + 1, updated_at=utcnow())
        )
        if result.rowcount != 1:
            raise ConflictError(copy_text("workflow.apply.validate_decision.text_01"))
    elif row["request_type"] == "mission":
        await apply_mission(connection, actor, row, payload)
    if row["request_type"] in {"manual_adjustment", "post"} and (links := post_links(snapshot)):
        await _register_posts(connection, actor, row, snapshot, links)
    await apply_effects(connection, actor, row["request_id"], payload.get("effects", []))
    if row["request_type"] == "manual_adjustment" and snapshot.get("target_puppets"):
        await apply_target_puppets(connection, row, snapshot)


async def _register_posts(connection, actor, row, snapshot, links):
    """Record all newly accepted posts in the same transaction as the effects they justify."""
    reviewed_at = utcnow()
    for url in links:
        await add(
            connection,
            m.CharacterPost,
            character_id=row["subject_character_id"],
            post_type=snapshot["post_type"],
            url=url,
            normalized_url=normalize_post_url(url),
            posted_at=_datetime(snapshot.get("posted_at") or row["submitted_at"]),
            comment=snapshot.get("comment"),
            status="approved",
            reviewed_by=actor.user_id,
            reviewed_at=reviewed_at,
            source_request_id=row["request_id"],
        )


def _datetime(value: str | datetime | None) -> datetime | None:
    """Restore an ISO timestamp from the workflow snapshot before applying it."""
    return datetime.fromisoformat(value) if isinstance(value, str) else value


async def _plan_effects(
    context: EffectContext, effects: list[dict[str, Any]] | tuple[dict[str, Any], ...]
) -> list[EffectChange]:
    """Prepare effect handlers and their projections on the current transaction."""
    normalized = normalize_effects(effects)
    # All character locks precede resource locks, in the same order across requests.
    for character_id in sorted({effect["character_id"] for effect in normalized}):
        character = await one(
            context.connection, m.Character, m.Character.character_id == character_id, lock=context.lock
        )
        if character is None:
            raise ApplicationValidationError(copy_text("workflow.apply._plan_effects.text_01"))
        await require_character_access(context.connection, context.actor, character, admin=True)
    changes: list[EffectChange] = []
    for effect in normalized:
        before, after = await EFFECT_HANDLERS[effect["kind"]].project(context, effect)
        changes.append({"effect": deepcopy(effect), "before": before, "after": after})
    await validate_inventory_projection(context, changes)
    return changes


async def inspect_effects(
    connection: AsyncConnection,
    actor: Actor,
    effects: list[dict[str, Any]] | tuple[dict[str, Any], ...],
    *,
    lock: bool = False,
) -> list[Effect]:
    """Validate scope and cumulative state without recording any effects."""
    changes = await _plan_effects(EffectContext(connection, actor, lock), effects)
    return [change["effect"] for change in changes]


async def preview_effects(
    connection: AsyncConnection,
    actor: Actor,
    effects: list[dict[str, Any]] | tuple[dict[str, Any], ...],
) -> list[EffectChange]:
    """Return the same ordered changes used by approval, without writes."""
    return await _plan_effects(EffectContext(connection, actor), effects)


async def apply_effects(
    connection: AsyncConnection,
    actor: Actor,
    request_id: int,
    effects: list[dict[str, Any]] | tuple[dict[str, Any], ...],
) -> None:
    """Lock and validate every target before persisting the ordered effect plan."""
    context = EffectContext(connection, actor, lock=True)
    changes = await _plan_effects(context, effects)
    try:
        for change in changes:
            await EFFECT_HANDLERS[change["effect"]["kind"]].persist(context, request_id, change)
        await validate_persisted_inventory(context)
    except DBAPIError as exc:
        if any(change["effect"]["kind"] == "inventory" for change in changes):
            raise_inventory_integrity_error(exc)
        raise
