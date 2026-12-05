"""Project current clan and element descriptions without granting character effects."""

from collections.abc import Iterable, Mapping
from typing import Any

from sw_bot.modules.catalogs.lineage_text import normalize_lineage_text


def _normalized(text: str) -> str:
    """Fold whitespace and case for inherited description comparisons."""
    return " ".join(text.split()).casefold()


def _ability_description(abilities: list[Mapping[str, Any]]) -> str:
    """Merge distinct ability descriptions and append conditions absent from their text."""
    descriptions = []
    conditions = []
    for ability in abilities:
        description = str(ability.get("description") or "").strip()
        name = str(ability.get("name") or "").strip()
        source = ability.get("source")
        source_section = source.get("section") if isinstance(source, Mapping) else None
        if name and name != source_section and not _normalized(description).startswith(_normalized(name)):
            description = f"{name}: {description}" if description else name
        if description:
            descriptions.append(description)
        for condition in ability.get("conditions") or []:
            if isinstance(condition, str) and condition.strip():
                conditions.append(condition.strip())
    if not descriptions:
        return ""
    combined = "\n\n".join(dict.fromkeys(descriptions))
    remaining = []
    normalized = _normalized(combined)
    seen = set()
    for condition in conditions:
        key = _normalized(condition)
        if key not in normalized and key not in seen:
            remaining.append(condition)
            seen.add(key)
    if remaining:
        combined += "\n\nУсловия:\n" + "\n\n".join(remaining)
    return combined


def _stage_description(definition: Mapping[str, Any], description: str) -> str:
    """Distinguish a recorded stage from the catalog's conditional progression rules."""
    stages = [stage for stage in definition.get("stages") or [] if isinstance(stage, Mapping)]
    if stages:
        selected = next((stage for stage in stages if stage.get("code") == definition.get("stage_code")), None)
        current = selected.get("name") if selected else definition.get("stage_code") or "не указана"
        if definition.get("bonuses") is not None:
            return "\n\n".join(filter(None, [f"Текущая стадия: {current}", description]))
        stage_lines = [
            f"Текущая стадия: {current}",
            "Стадии из справочника: " + ", ".join(str(stage.get("name") or stage.get("code")) for stage in stages),
        ]
        for stage in stages:
            text = str(stage.get("description") or "").strip()
            if text and _normalized(text) not in _normalized(description):
                stage_lines.append(text)
            for condition in stage.get("conditions") or []:
                if isinstance(condition, str) and _normalized(condition) not in _normalized(
                    description + "\n".join(stage_lines)
                ):
                    stage_lines.append("Условия: " + condition)
        description = "\n\n".join(filter(None, [*stage_lines, description]))
    return description


def _project_definition(definition: Mapping[str, Any], origin_kind: str) -> dict[str, Any] | None:
    """Build a descriptive feature from one clan or element definition and its provenance."""
    abilities = [ability for ability in definition.get("abilities") or [] if isinstance(ability, Mapping)]
    bonuses = definition.get("bonuses")
    description = _stage_description(
        definition,
        normalize_lineage_text(bonuses) if isinstance(bonuses, str) else _ability_description(abilities),
    )
    if mechanics := definition.get("hidden_mechanics"):
        description = "\n\n".join(filter(None, (description, "Скрытые механики\n" + mechanics)))
    if not description:
        return None
    name = str(definition["name"])
    affiliation_kind = definition.get("affiliation_kind", "clan")
    if origin_kind == "element":
        title = (
            f"Особенности {'улучшенного генома' if definition.get('kind') == 'kekkei_genkai' else 'стихии'} «{name}»"
        )
    else:
        labels = {
            "clan": "Способности клана",
            "family": "Особенности семьи",
            "cult": "Особенности культа",
            "community": "Особенности сообщества",
            "role": "Особенности роли",
            "none": "Особенности",
        }
        title = f"{labels.get(affiliation_kind, 'Особенности')} «{name}»"
    sources = [ability["source"] for ability in abilities if isinstance(ability.get("source"), Mapping)]
    source_url = definition.get("source_url") or next(
        (source.get("url") for source in sources if source.get("url")), None
    )
    source_sha256 = definition.get("source_sha256") or next(
        (source.get("raw_sha256") for source in sources if source.get("raw_sha256")), None
    )
    return {
        "feature_type": "clan" if origin_kind == "clan" else "other",
        "name": title,
        "description": description,
        "inherited": True,
        "origin_kind": origin_kind,
        "origin_id": definition.get(f"{origin_kind}_id"),
        "origin_name": name,
        "affiliation_kind": affiliation_kind if origin_kind == "clan" else None,
        "source_url": source_url,
        "source_sha256": source_sha256,
        "ability_sources": sources,
        "stage_code": definition.get("stage_code"),
    }


def project_inherited_features(
    clan: Mapping[str, Any] | None, elements: Iterable[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Group abilities of actual memberships, never merely eligible related elements."""
    definitions = ([("clan", clan)] if clan is not None else []) + [("element", element) for element in elements]
    features = []
    seen = set()
    for origin_kind, definition in definitions:
        identity = (origin_kind, definition.get(f"{origin_kind}_id"))
        if identity in seen:
            continue
        seen.add(identity)
        feature = _project_definition(definition, origin_kind)
        if feature is not None:
            features.append(feature)
    return features
