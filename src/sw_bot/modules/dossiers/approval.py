"""Validation and materialization of an initial, administrator-approved dossier."""

import json
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from sw_bot.application.character_access import require_subject_access
from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.application.identity import Actor
from sw_bot.application.policies import require_village_admin
from sw_bot.database import models as m
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.authors import is_self_author
from sw_bot.modules.catalogs.references import import_references as _import_references
from sw_bot.modules.catalogs.service import resolve
from sw_bot.modules.catalogs.technique_access import (
    UNIVERSAL_CONTROL_KINDS,
    learning_error,
    learning_requirements,
    require_access_many,
)
from sw_bot.modules.catalogs.technique_proposals import TECHNIQUE_KINDS, normalize_technique_proposal
from sw_bot.modules.dossiers.contracts import DossierSnapshot, validate_snapshot
from sw_bot.modules.dossiers.genomes import resolve_genome_stages
from sw_bot.modules.dossiers.inventory_import import (
    materialize_inventory,
    modification_attribution,
    modification_facts,
    validate_materialized_inventory,
)
from sw_bot.modules.dossiers.inventory_preflight import validate_inventory_preflight
from sw_bot.modules.registration.access import (
    bind_registration_links,
    registration_for_request,
    require_clan_for_village,
    require_registration_references,
    require_role_slot,
)
from sw_bot.modules.workflow.storage import add, one, utcnow
from sw_bot.shared.text import uppercase_initial


def _clan_correction(registration, clan_id):
    """Bind the reviewer correction to the registration and its previous origin."""
    return {
        "registration_request_id": registration.request_id,
        "previous_clan_id": registration.clan_id,
        "previous_clanless_bonus_kind": registration.clanless_bonus_kind,
        "clan_id": clan_id,
    }


async def _check_import_origin(connection, registration, village, clan_id, correction):
    """Verify that the dossier's origin matches the registration or an explicit correction."""
    if village != registration.village_id or clan_id is None or clan_id == registration.clan_id:
        require_registration_references(registration, village_id=village, clan_id=clan_id)
        return
    await require_clan_for_village(connection, clan_id, village)
    if correction != _clan_correction(registration, clan_id):
        raise ApplicationValidationError(copy_text("registration.dossier_confirm_clan_required"))


async def import_clan_correction(connection, actor, row, payload):
    """Capture an explicit clan correction for an already reviewed initial dossier."""
    registration = await registration_for_request(connection, row)
    if registration is None:
        raise ApplicationValidationError(copy_text("registration.dossier_confirm_clan_unavailable"))
    require_village_admin(actor, registration.village_id)
    profile = payload["snapshot"]["profile"]
    resolutions = payload["resolutions"]
    village = await resolve(connection, "village", profile["village"], "profile.village", resolutions)
    clan_id = await resolve(connection, "clan", profile["clan"], "profile.clan", resolutions)
    if village != registration.village_id or clan_id is None or clan_id == registration.clan_id:
        raise ApplicationValidationError(copy_text("registration.dossier_confirm_clan_unavailable"))
    await require_clan_for_village(connection, clan_id, village)
    return _clan_correction(registration, clan_id)


async def validate_import(
    connection: AsyncConnection, actor: Actor, row: Mapping[str, Any], payload: Mapping[str, Any]
) -> list[str]:
    """Validate the complete import before materializing any accepted data."""
    snapshot = DossierSnapshot.from_dict(payload["snapshot"])
    issues = [
        f"{issue.path}: {issue.message}" for issue in validate_snapshot(snapshot, for_approval=True) if issue.blocking
    ]
    registration = None
    try:
        registration = await registration_for_request(connection, row)
        if registration is not None:
            bind_registration_links(snapshot.to_dict(), registration)
    except ApplicationValidationError as exc:
        issues.append(exc.public_message)
    references = {}
    for path, kind, reference, metadata in _import_references(snapshot.to_dict()):
        try:
            references[path] = await resolve(
                connection,
                kind,
                reference,
                path,
                payload["resolutions"],
                metadata=metadata,
                actor=actor,
                subject_user_id=row["submitter_user_id"],
            )
        except ApplicationValidationError as exc:
            issues.append(exc.public_message)
    village = references.get("profile.village")
    if registration is not None:
        try:
            await _check_import_origin(
                connection,
                registration,
                village,
                references.get("profile.clan"),
                payload.get("registration_clan_correction"),
            )
        except ApplicationValidationError as exc:
            issues.append(exc.public_message)
    try:
        await require_role_slot(connection, references.get("profile.clan"))
    except ApplicationValidationError as exc:
        issues.append(exc.public_message)
    await require_subject_access(
        connection,
        actor,
        owner_user_id=row["submitter_user_id"],
        village_id=village,
        subject=(row["request_id"], "request"),
    )
    require_village_admin(actor, village)
    _, genome_issues = await resolve_genome_stages(connection, snapshot.to_dict(), references, payload["resolutions"])
    issues.extend(genome_issues)
    issues.extend(await _technique_access_issues(connection, actor, snapshot, references, payload["resolutions"]))
    issues.extend(_validate_import_details(snapshot))
    issues.extend(await validate_inventory_preflight(connection, snapshot, payload["resolutions"], references))
    return issues


async def _technique_access_issues(connection, actor, snapshot, references, resolutions):
    """Check the proposed clan and affinities before creating any character rows."""
    character = {
        "character_id": None,
        "clan_id": references.get("profile.clan"),
        "element_ids": [
            value
            for path, value in references.items()
            if path.startswith(("elements.", "genomes.")) and value is not None
        ],
    }
    issues = []
    for kind in TECHNIQUE_KINDS:
        resolved = {
            f"techniques.{index}.name": references[f"techniques.{index}.name"]
            for index, technique in enumerate(snapshot.techniques)
            if technique["kind"] == kind and references.get(f"techniques.{index}.name") is not None
        }
        if resolved:
            entries = await learning_requirements(connection, set(resolved.values()), kind=kind)
            for path, identifier in resolved.items():
                if entry := entries.get(identifier):
                    error = (
                        copy_text("technique_proposal.review_pending")
                        if kind == "social" and not entry["access_reviewed"]
                        else learning_error(entry, character)
                    )
                    if error:
                        issues.append(f"{path}: {error}")
    for path, kind, name, source in _import_references(snapshot.to_dict()):
        metadata = resolutions.get(path, {}).get("metadata", {})
        if (
            kind in TECHNIQUE_KINDS
            and path.startswith("techniques.")
            and path in references
            and references[path] is None
            and resolutions.get(path, {}).get("create_new") is True
        ):
            fields = await normalize_technique_proposal(connection, actor, kind, name, source, metadata)
            if control_id := fields.get("chakra_control_stat_id"):
                fields["control_element_id"] = await _control_affinity(connection, control_id)
            if error := learning_error(fields, character):
                issues.append(f"{path}: {error}")
    return issues


async def _control_affinity(connection, control_id):
    """Universal chakra controls impose no element restriction."""
    result = await connection.execute(
        sa.select(m.StatType.element_id)
        .outerjoin(m.Element, m.Element.element_id == m.StatType.element_id)
        .where(m.StatType.stat_type_id == control_id, m.Element.kind.not_in(UNIVERSAL_CONTROL_KINDS))
    )
    return result.scalar_one_or_none()


def _validate_import_details(snapshot: DossierSnapshot) -> list[str]:
    """Validate reference-dependent dossier facts before writing the accepted character."""
    issues: list[str] = []
    for index, feature in enumerate(snapshot.features):
        if not feature["description"] or not feature["feature_type"] or feature["is_active"] is None:
            issues.append(copy_text("dossiers.approval._validate_import_details.text_01", index=index))
    for index, item in enumerate(snapshot.inventory):
        if (
            snapshot.schema_version == 1
            and item["modifications"]
            and item["quantity"] is not None
            and Decimal(item["quantity"]) != 1
        ):
            issues.append(copy_text("dossiers.approval._validate_import_details.text_02", index=index))
        if (
            snapshot.schema_version == 2
            and item["modifications"]
            and item["quantity"] is not None
            and Decimal(item["quantity"]) != Decimal(item["quantity"]).to_integral_value()
        ):
            issues.append(copy_text("dossiers.approval._validate_import_details.text_03", index=index))
        for modification in item["modifications"]:
            if not all(modification[key] for key in ("name", "description", "modification_type")):
                issues.append(copy_text("dossiers.approval._validate_import_details.text_04", index=index))
    return issues


# pylint: disable-next=too-many-locals
async def apply_import(
    connection: AsyncConnection,
    actor: Actor,
    row: Mapping[str, Any],
    snapshot: Mapping[str, Any],
    resolutions: Mapping[str, Any],
    *,
    clan_correction: Mapping[str, Any] | None = None,
) -> int:
    """Materialize a reviewed dossier on the caller's decision transaction."""
    owner = row["submitter_user_id"]
    await one(connection, m.TelegramUser, m.TelegramUser.user_id == owner, lock=True)
    registration = await registration_for_request(connection, row)
    if registration is not None:
        snapshot = bind_registration_links(snapshot, registration)
    existing = (
        await connection.execute(
            sa.select(m.Character.character_id).where(m.Character.user_id == owner, m.Character.status == "active")
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise ConflictError(copy_text("dossiers.approval.apply_import.text_01"))
    source_references = list(_import_references(snapshot))
    draft_owned, other = [], []
    for item in source_references:
        path, kind, _, _ = item
        owner_dossier = kind in TECHNIQUE_KINDS and resolutions.get(path, {}).get("metadata", {}).get("owner_dossier")
        (draft_owned if owner_dossier is True else other).append(item)
    created_techniques: set[tuple[str, int]] = set()
    refs = await _materialize_references(connection, actor, owner, other, resolutions, created_techniques)
    profile = snapshot["profile"]
    if registration is not None:
        await _check_import_origin(
            connection, registration, refs.get("profile.village"), refs.get("profile.clan"), clan_correction
        )
    await require_subject_access(
        connection,
        actor,
        owner_user_id=owner,
        village_id=refs.get("profile.village"),
        subject=(row["request_id"], "request"),
    )
    require_village_admin(actor, refs.get("profile.village"))
    genome_stages, genome_issues = await resolve_genome_stages(connection, snapshot, refs, resolutions)
    if genome_issues:
        raise ApplicationValidationError("\n".join(genome_issues))
    await require_role_slot(connection, refs.get("profile.clan"), lock=True)
    character_id = await add(
        connection,
        m.Character,
        user_id=owner,
        name=profile["name"],
        age=profile["age"],
        height_cm=profile["height_cm"],
        weight_kg=profile["weight_kg"],
        village_id=refs.get("profile.village"),
        rank_id=refs.get("profile.rank"),
        clan_id=refs.get("profile.clan"),
        biography=profile["biography"],
        questionnaire_url=profile.get("questionnaire_url"),
        origin_post_urls=profile.get("origin_post_urls") or [],
        notes=profile["notes"],
        status="active",
        is_active=True,
        creation_request_id=row["request_id"],
        registration_request_id=registration.request_id if registration is not None else None,
        profile_version=1,
    )
    if draft_owned:
        refs.update(
            await _materialize_references(
                connection, actor, owner, draft_owned, resolutions, created_techniques, character_id=character_id
            )
        )
    context = ImportContext(
        connection,
        character_id,
        row["request_id"],
        refs,
        genome_stages=genome_stages,
        new_social_ids=frozenset(identifier for kind, identifier in created_techniques if kind == "social"),
        self_author_paths=frozenset(
            path
            for path, kind, reference, _ in source_references
            if kind == "author" and is_self_author(reference, profile["name"], resolutions.get(path))
        ),
    )
    context = replace(context, feature_ids=await _import_progression(context, snapshot))
    await _import_techniques(context, snapshot["techniques"])
    if snapshot.get("schema_version", 1) == 2:
        await materialize_inventory(context, snapshot)
    else:
        await _import_inventory(context, snapshot)
    await _import_wallet_statistics(context, actor, snapshot)
    if snapshot.get("schema_version", 1) == 2:
        await validate_materialized_inventory(context)
    return character_id


# pylint: disable-next=too-many-arguments,too-many-positional-arguments
async def _materialize_references(
    connection, actor, owner, entries, resolutions, created_techniques, *, character_id=None
):
    """Materialize repeated definitions once per import, using an owner ID when available."""
    refs = {}
    proposed_definitions = {}
    for path, kind, reference, metadata in entries:
        resolution = resolutions.get(path, {})
        proposal = None
        if resolution.get("create_new") is True:
            supplied = resolution.get("metadata", {})
            full_definition = kind == "item" or (kind in TECHNIQUE_KINDS and "name" in supplied)
            definition = supplied if full_definition else {**metadata, **supplied}
            proposal = json.dumps((kind, reference, definition), sort_keys=True, ensure_ascii=False)
        if proposal is not None and proposal in proposed_definitions:
            refs[path] = proposed_definitions[proposal]
            continue
        refs[path] = await resolve(
            connection,
            kind,
            reference,
            path,
            resolutions,
            create=True,
            metadata=metadata,
            actor=actor,
            subject_user_id=owner,
            dossier_character_id=character_id,
            created_techniques=created_techniques,
        )
        if proposal is not None:
            proposed_definitions[proposal] = refs[path]
    return refs


@dataclass(frozen=True)
class ImportContext:
    """Identifiers and resolved catalogs shared by one atomic import."""

    connection: AsyncConnection
    character_id: int
    request_id: int
    references: Mapping[str, int | None]
    feature_ids: Mapping[str, int] = field(default_factory=dict)
    genome_stages: Mapping[str, str | None] = field(default_factory=dict)
    self_author_paths: frozenset[str] = frozenset()
    new_social_ids: frozenset[int] = frozenset()


async def _import_progression(context: ImportContext, snapshot: Mapping[str, Any]) -> dict[str, int]:
    """Persist reviewed stats, class acquisitions, element stages and features."""
    feature_ids = {}
    for index, stat in enumerate(snapshot["stats"]):
        await add(
            context.connection,
            m.CharacterStat,
            character_id=context.character_id,
            stat_type_id=context.references[f"stats.{index}.code"],
            base_value=stat["base"],
            bonus_value=stat["bonus"],
            temporary_value=stat["temporary"],
        )
    for index, _ in enumerate(snapshot["classes"]):
        await add(
            context.connection,
            m.CharacterClass,
            character_id=context.character_id,
            class_id=context.references[f"classes.{index}"],
            source_request_id=context.request_id,
            is_active=True,
        )
    for index, _ in enumerate(snapshot["elements"]):
        await add(
            context.connection,
            m.CharacterElement,
            character_id=context.character_id,
            element_id=context.references[f"elements.{index}"],
            grant_type="import",
        )
    for index, _ in enumerate(snapshot.get("genomes", [])):
        path = f"genomes.{index}.name"
        await add(
            context.connection,
            m.CharacterElement,
            character_id=context.character_id,
            element_id=context.references[path],
            stage_code=context.genome_stages.get(path),
            grant_type="import",
        )
    for feature in snapshot["features"]:
        values = {key: value for key, value in feature.items() if key != "key"}
        if isinstance(values.get("description"), str):
            values["description"] = uppercase_initial(values["description"])
        feature_id = await add(
            context.connection,
            m.CharacterFeature,
            character_id=context.character_id,
            **values,
            removed_at=utcnow() if feature["is_active"] is False else None,
        )
        if feature.get("key"):
            feature_ids[feature["key"]] = feature_id
    for index, reputation in enumerate(snapshot["reputations"]):
        await add(
            context.connection,
            m.CharacterReputation,
            character_id=context.character_id,
            village_id=context.references[f"reputations.{index}.village"],
            value=reputation["value"],
        )
    return feature_ids


async def _import_techniques(context: ImportContext, techniques: list[dict[str, Any]]) -> None:
    """Check combat requirements together and insert learned techniques by catalog kind."""
    combat, social = [], []
    for index, technique in enumerate(techniques):
        technique_id = context.references[f"techniques.{index}.name"]
        values = {
            "character_id": context.character_id,
            "status": technique["status"],
            "source_request_id": context.request_id,
        }
        if technique["kind"] == "combat":
            combat.append(
                {**values, "combat_technique_id": technique_id, "training_posts": technique["training_posts"]}
            )
        else:
            social.append({**values, "social_technique_id": technique_id})
    if combat:
        await require_access_many(
            context.connection, (row["combat_technique_id"] for row in combat), context.character_id
        )
        await context.connection.execute(sa.insert(m.CharacterCombatTechnique), combat)
    if social:
        social_ids = {row["social_technique_id"] for row in social}
        await require_access_many(
            context.connection, social_ids - context.new_social_ids, context.character_id, kind="social"
        )
        await require_access_many(
            context.connection,
            social_ids & context.new_social_ids,
            context.character_id,
            kind="social",
            allow_unreviewed=True,
        )
        await context.connection.execute(sa.insert(m.CharacterSocialTechnique), social)


async def _import_inventory(context: ImportContext, snapshot: Mapping[str, Any]) -> None:
    """Materialize the inventory using the version-specific snapshot representation."""
    pending = list(enumerate(snapshot["inventory"]))
    items = {}
    while pending:
        progress = False
        for index, item in list(pending):
            if item["parent_key"] and item["parent_key"] not in items:
                continue
            item_id = await add(
                context.connection,
                m.InventoryItem,
                character_id=context.character_id,
                item_template_id=context.references[f"inventory.{index}.name"],
                parent_item_id=items.get(item["parent_key"]),
                location=None if item["parent_key"] else item["location"],
                equipment_slot=item["equipment_slot"],
                quantity=item["quantity"],
                condition=item["condition"],
                durability=item["durability"],
                source_request_id=context.request_id,
            )
            items[item["key"]] = item_id
            for modification_index, modification in enumerate(item["modifications"]):
                author_id = context.references.get(f"inventory.{index}.modifications.{modification_index}.author")
                path = f"inventory.{index}.modifications.{modification_index}.author"
                if path in context.self_author_paths:
                    author_id = context.character_id
                properties = modification_facts(modification, item)
                await add(
                    context.connection,
                    m.ItemModification,
                    inventory_item_id=item_id,
                    name=modification["name"],
                    modification_type=modification["modification_type"],
                    description=modification["description"],
                    properties=properties,
                    **(await modification_attribution(context, snapshot, modification, properties, author_id)),
                    author_label=modification["author"],
                    source_request_id=context.request_id,
                )
            pending.remove((index, item))
            progress = True
        if not progress:
            raise ApplicationValidationError(copy_text("dossiers.approval._import_inventory.text_01"))


async def _import_wallet_statistics(context: ImportContext, actor: Actor, snapshot: Mapping[str, Any]) -> None:
    """Persist the initial wallet ledger, battle and mission statistics from the reviewed snapshot."""
    if snapshot["wallet_ryo"] is not None:
        await add(context.connection, m.CharacterWallet, character_id=context.character_id, balance_ryo=0)
        await add(
            context.connection,
            m.WalletTransaction,
            character_id=context.character_id,
            amount_ryo=snapshot["wallet_ryo"],
            balance_before_ryo=0,
            balance_after_ryo=snapshot["wallet_ryo"],
            source_request_id=context.request_id,
            operation_key=f"import:{context.request_id}:wallet",
            description="Подтверждённый начальный баланс досье",
            created_by=actor.user_id,
        )
    if snapshot["battle_statistics"] is not None:
        await add(
            context.connection,
            m.CharacterBattleStatistic,
            character_id=context.character_id,
            **snapshot["battle_statistics"],
        )
    for statistic in snapshot["mission_statistics"]:
        await add(
            context.connection,
            m.CharacterMissionStatistic,
            character_id=context.character_id,
            mission_rank=statistic["rank"],
            success_count=statistic["successes"],
            failure_count=statistic["failures"],
        )
