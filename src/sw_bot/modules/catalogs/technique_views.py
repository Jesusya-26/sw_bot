"""Attach shared technique metadata to read-only dossier projections."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from copy import deepcopy
from typing import Any
from unicodedata import normalize

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from sw_bot.database.models import CombatTechnique, SocialTechnique, StatType

from .technique_access import public_social_visibility
from .technique_rules import normalize_combat_values

TECHNIQUE_VIEW_FIELDS = (
    "name",
    "rank",
    "technique_type",
    "technique_subtype",
    "description",
    "chakra_control_required",
    "activation_chakra_cost",
    "activation_cost_override",
    "maintenance_chakra_cost",
    "maintenance_cost_override",
    "maintenance_enabled",
    "attack_speed",
    "chakra_control_stat_id",
)


def _name(value: Any) -> str:
    """Ignore typography and case without turning a name lookup into fuzzy search."""
    return " ".join(normalize("NFKC", str(value or "")).casefold().replace("ё", "е").split())


def linked_combat_view(technique: Mapping[str, Any]) -> dict[str, Any]:
    """Project an accepted technique using its already authorized catalog join."""
    result = deepcopy(dict(technique))
    result["catalog_status"] = "found"
    result["catalog_entry"] = normalize_combat_values(
        {field: technique.get(field) for field in (*TECHNIQUE_VIEW_FIELDS, "chakra_control_name")}
    )
    return result


async def resolve_technique_views(
    connection: AsyncConnection, techniques: Sequence[Mapping[str, Any]], *, visibility=True, social_visibility=None
) -> list[dict[str, Any]]:
    """Project canonical catalog facts without changing the submitted snapshot."""
    views = [deepcopy(dict(technique)) for technique in techniques]
    combat = [view for view in views if view.get("kind", "combat") == "combat"]
    social = [view for view in views if view.get("kind") == "social"]
    entries = (
        (
            await connection.execute(
                sa.select(
                    *(getattr(CombatTechnique, field) for field in TECHNIQUE_VIEW_FIELDS),
                    StatType.name.label("chakra_control_name"),
                )
                .outerjoin(StatType, StatType.stat_type_id == CombatTechnique.chakra_control_stat_id)
                .where(visibility)
            )
        ).mappings()
        if combat
        else []
    )
    by_name = defaultdict(list)
    for entry in entries:
        by_name[_name(entry["name"])].append(dict(entry))
    for technique in combat:
        technique.pop("catalog_entry", None)
        matches = by_name.get(_name(technique.get("name")), [])
        technique["catalog_status"] = "missing" if not matches else "ambiguous"
        if len(matches) == 1:
            technique["catalog_status"] = "found"
            technique["catalog_entry"] = normalize_combat_values(deepcopy(matches[0]))
            technique.update(deepcopy(technique["catalog_entry"]))
    if social:
        condition = public_social_visibility() if social_visibility is None else social_visibility
        await _resolve_social_views(connection, social, condition)
    return views


async def _resolve_social_views(connection: AsyncConnection, techniques: list[dict[str, Any]], visibility) -> None:
    """Use one authoritative social definition while retaining personal progress."""
    entries = (await connection.execute(sa.select(SocialTechnique).where(visibility))).mappings()
    by_name = defaultdict(list)
    for entry in entries:
        by_name[_name(entry["name"])].append(dict(entry))
    for technique in techniques:
        technique.pop("catalog_entry", None)
        matches = by_name.get(_name(technique.get("name")), [])
        technique["catalog_status"] = "missing" if not matches else "ambiguous"
        if len(matches) == 1:
            technique["catalog_status"] = "found"
            technique["catalog_entry"] = deepcopy(matches[0])
            technique.update({key: deepcopy(matches[0][key]) for key in ("name", "description", "category")})
