"""Validate explicitly stated improved genome stages before dossier approval."""

from collections.abc import Mapping

import sqlalchemy as sa

from sw_bot.database import models as db
from sw_bot.messages import text as copy_text


def stage_code(stages: list, reference: str | None) -> str | None:
    """Accept one literal catalog code, name or declared alias without numeric guesses."""
    if reference is None or not reference.strip():
        return None
    exact = [stage for stage in stages if isinstance(stage, Mapping) and stage.get("code") == reference.strip()]
    if len(exact) == 1:
        return exact[0]["code"]
    wanted = " ".join(reference.split()).casefold().replace("ё", "е")
    matches = []
    for stage in stages:
        if not isinstance(stage, Mapping):
            continue
        aliases = stage.get("aliases") or []
        values = [stage.get("code"), stage.get("name"), *(aliases if isinstance(aliases, list) else [])]
        if any(
            isinstance(value, str) and " ".join(value.split()).casefold().replace("ё", "е") == wanted
            for value in values
        ):
            matches.append(stage.get("code"))
    if len(matches) != 1 or not isinstance(matches[0], str):
        raise ValueError(copy_text("dossiers.genomes.stage_code.text_01"))
    return matches[0]


async def resolve_genome_stages(connection, snapshot, references, resolutions=None):
    """Return canonical stages and precise blocking paths without creating any rows."""
    selected = {}
    issues = []
    memberships = {references.get(f"elements.{index}") for index, _ in enumerate(snapshot.get("elements", []))}
    memberships.discard(None)
    for index, genome in enumerate(snapshot.get("genomes", [])):
        path = f"genomes.{index}.name"
        element_id = references.get(path)
        if element_id is None:
            proposal = (resolutions or {}).get(path) or {}
            if proposal.get("create_new") is not True:
                continue
            definition = {"kind": "kekkei_genkai", **proposal.get("metadata", {})}
        else:
            definition = (
                (await connection.execute(sa.select(db.Element).where(db.Element.element_id == element_id)))
                .mappings()
                .one_or_none()
            )
            if definition is None:
                issues.append(copy_text("dossiers.genomes.resolve_genome_stages.text_01", path=path))
                continue
            if element_id in memberships:
                issues.append(copy_text("dossiers.genomes.resolve_genome_stages.text_02", path=path))
                continue
            memberships.add(element_id)
        if definition.get("kind") != "kekkei_genkai":
            issues.append(copy_text("dossiers.genomes.resolve_genome_stages.text_03", path=path))
            continue
        try:
            selected[path] = stage_code(definition.get("stages") or [], genome.get("stage"))
        except ValueError as exc:
            issues.append(f"genomes.{index}.stage: {exc}")
    return selected, issues
