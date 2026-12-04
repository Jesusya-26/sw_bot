"""Validate prepared payloads against the same carrier limits as PostgreSQL."""

import sqlalchemy as sa

from sw_bot.database.models import CombatTechnique
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.technique_order import RANKS
from sw_bot.modules.inventory.authorship import parse_ninjutsu


async def sealed_technique_issues(connection, snapshot, resolutions, references, facts, profiles):
    """Check both accepted catalog profiles and complete proposed definitions."""
    carriers = [
        (index, item)
        for index, item in enumerate(snapshot.inventory)
        if index in facts and item.get("sealed_technique")
    ]
    if not carriers:
        return []
    ids = {
        references.get(f"inventory.{index}.sealed_technique.{field}")
        for index, _ in carriers
        for field in ("technique", "sealing_technique")
    } - {None}
    techniques = (
        {
            row["combat_technique_id"]: row
            for row in (
                await connection.execute(sa.select(CombatTechnique).where(CombatTechnique.combat_technique_id.in_(ids)))
            ).mappings()
        }
        if ids
        else {}
    )
    issues = []
    for index, item in carriers:
        path = f"inventory.{index}.sealed_technique"
        if item["sealed_technique"].get("is_artisan_prepared") is True:
            issues.extend(_artisan_issues(index, item, techniques, references, resolutions))
            continue
        profile = profiles.get(references.get(f"inventory.{index}.name")) or facts[index].get("container_profile")
        personal = item.get("sealing_profile")
        if personal is not None:
            if profile and profile.get("storage_kind") == "sealing":
                issues.append(copy_text("sealed_preflight.profile_conflict", path=path, name=item["name"]))
                continue
            profile = {**personal, "storage_kind": "sealing"}
        if (
            not profile
            or profile.get("storage_kind") != "sealing"
            or profile.get("allows_techniques") is not True
            or (personal is None and facts[index].get("is_container") is not True)
        ):
            issues.append(copy_text("sealed_preflight.carrier_required", path=path, name=item["name"]))
            continue
        payload_path = path + ".technique"
        technique = techniques.get(references.get(payload_path))
        if technique is None and resolutions.get(payload_path, {}).get("create_new"):
            technique = {**item["sealed_technique"]["technique"], **resolutions[payload_path].get("metadata", {})}
        if technique is None:
            continue  # An unresolved catalog reference already has its own actionable issue.
        rank, maximum = technique.get("rank"), profile.get("max_technique_rank")
        if rank not in RANKS or maximum not in RANKS:
            issues.append(copy_text("sealed_preflight.rank_required", path=path, name=item["name"]))
        elif RANKS.index(rank) > RANKS.index(maximum):
            issues.append(
                copy_text(
                    "sealed_preflight.rank_exceeded",
                    path=path,
                    name=item["name"],
                    technique=technique["name"],
                    rank=rank,
                    maximum=maximum,
                )
            )
        if profile.get("technique_specialization") in {"attack", "defense"} and profile[
            "technique_specialization"
        ] != technique.get("technique_type"):
            issues.append(
                copy_text("sealed_preflight.specialization", path=path, name=item["name"], technique=technique["name"])
            )
    return issues


def _artisan_issues(index, item, techniques, references, resolutions):
    """Validate reviewed creation evidence without consulting the maker's present classes."""
    path = f"inventory.{index}.sealed_technique"
    filling = item["sealed_technique"]
    issues = []
    if item.get("sealing_profile") or filling.get("source_feature_key"):
        issues.append(copy_text("artisan_seal.conflict", path=path + ".is_artisan_prepared"))
    if not filling.get("sealed_by") or parse_ninjutsu(filling.get("sealed_by")) is None:
        issues.append(copy_text("artisan_seal.creator_required", path=path + ".sealed_by"))
    resolved = {}
    for field in ("technique", "sealing_technique"):
        field_path = f"{path}.{field}"
        resolved[field] = techniques.get(references.get(field_path))
        if resolved[field] is None and resolutions.get(field_path, {}).get("create_new"):
            resolved[field] = {**(filling.get(field) or {}), **resolutions[field_path].get("metadata", {})}
    operation, payload = (resolved[field] for field in ("sealing_technique", "technique"))
    if operation is None:
        issues.append(copy_text("artisan_seal.operation_required", path=path + ".sealing_technique"))
    elif payload and (
        operation.get("rank") not in RANKS
        or payload.get("rank") not in RANKS
        or RANKS.index(operation["rank"]) < RANKS.index(payload["rank"])
        or references.get(path + ".sealing_technique") is not None
        and references.get(path + ".sealing_technique") == references.get(path + ".technique")
    ):
        issues.append(copy_text("artisan_seal.operation_invalid", path=path + ".sealing_technique"))
    return issues
