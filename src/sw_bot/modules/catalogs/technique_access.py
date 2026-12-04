"""Intersect optional clan and character restrictions independently of authorship."""

from collections.abc import Iterable, Mapping

import sqlalchemy as sa

from sw_bot.application.character_access import visible_character
from sw_bot.application.errors import ApplicationValidationError
from sw_bot.database import models as db
from sw_bot.database.models import Character, CombatTechnique, SocialTechnique
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.deletion import catalog_entry_available

UNIVERSAL_CONTROL_KINDS = ("simple_chakra", "yin", "yang")
TECHNIQUES = {
    "combat": (CombatTechnique, CombatTechnique.combat_technique_id),
    "social": (SocialTechnique, SocialTechnique.social_technique_id),
}


def can_learn(technique: Mapping, character: Mapping | None) -> bool:
    """An empty restriction is satisfied; every populated restriction must match."""
    return _missing_requirement(technique, character) is None


def _missing_requirement(technique, character):
    """Keep learning decisions and their human explanations on the same policy."""
    for field, target, reason in (("clan_id", "clan_id", "clan"), ("owner_character_id", "character_id", "owner")):
        required = technique.get(field)
        if required is not None and (character is None or character.get(target) != required):
            return reason
    elements = set(character.get("element_ids", ())) if character is not None else set()
    for field, reason in (("required_element_id", "element"), ("control_element_id", "control")):
        if technique.get(field) is not None and technique[field] not in elements:
            return reason
    return None


def learning_error(technique: Mapping, character: Mapping) -> str | None:
    """Name the technique and the actual unmet restriction without exposing private owners."""
    reason = _missing_requirement(technique, character)
    if reason is None:
        return None
    explanations = {
        "clan": copy_text("technique_access.clan_reason", name=technique.get("clan_name") or "из каталога"),
        "owner": copy_text("technique_access.owner_reason"),
        "element": copy_text(
            "technique_access.element_reason", name=technique.get("required_element_name") or "из каталога"
        ),
        "control": copy_text("technique_access.control_reason", name=technique.get("control_name") or "из каталога"),
    }
    return copy_text("technique_access.denied", name=technique["name"], reason=explanations[reason])


async def learning_requirements(connection, technique_ids, *, kind="combat"):
    """Load effective affinities once, excluding universal controls from ownership checks."""
    if kind == "social":
        rows = (
            await connection.execute(
                sa.select(SocialTechnique, db.Clan.name.label("clan_name"))
                .outerjoin(db.Clan, db.Clan.clan_id == SocialTechnique.clan_id)
                .where(
                    SocialTechnique.social_technique_id.in_(technique_ids),
                    catalog_entry_available("social", SocialTechnique.social_technique_id),
                )
            )
        ).mappings()
        return {row["social_technique_id"]: dict(row) for row in rows}
    required = db.Element.__table__.alias("required_element")
    rows = (
        await connection.execute(
            sa.select(
                CombatTechnique,
                sa.case((db.Element.kind.in_(UNIVERSAL_CONTROL_KINDS), None), else_=db.StatType.element_id).label(
                    "control_element_id"
                ),
                db.StatType.name.label("control_name"),
                required.c.name.label("required_element_name"),
                db.Clan.name.label("clan_name"),
            )
            .outerjoin(db.StatType, db.StatType.stat_type_id == CombatTechnique.chakra_control_stat_id)
            .outerjoin(db.Element, db.Element.element_id == db.StatType.element_id)
            .outerjoin(required, required.c.element_id == CombatTechnique.required_element_id)
            .outerjoin(db.Clan, db.Clan.clan_id == CombatTechnique.clan_id)
            .where(
                CombatTechnique.combat_technique_id.in_(technique_ids),
                catalog_entry_available("combat", CombatTechnique.combat_technique_id),
            )
        )
    ).mappings()
    return {row["combat_technique_id"]: dict(row) for row in rows}


async def visibility(connection, actor, *, kind="combat"):
    """Intersect player restrictions; village staff can inspect only their administrative scope."""
    model, key = TECHNIQUES[kind]
    available = catalog_entry_available(kind, key)
    if actor.is_superadmin:
        return available
    if actor.admin_village_ids:
        allowed_clans = sa.select(db.Clan.clan_id).where(
            sa.or_(db.Clan.village_id.is_(None), db.Clan.village_id.in_(actor.admin_village_ids))
        )
        allowed_owners = sa.select(Character.character_id).where(visible_character(actor))
        return sa.and_(
            available,
            model.access_reviewed.is_(True),
            sa.or_(model.clan_id.is_(None), model.clan_id.in_(allowed_clans)),
            sa.or_(model.owner_character_id.is_(None), model.owner_character_id.in_(allowed_owners)),
        )
    character = await player_character(connection, actor.user_id)
    return character_visibility(character, kind=kind)


def character_visibility(character, *, kind, include_unreviewed=False):
    """Apply learning restrictions to the recipient of the technique."""
    model, key = TECHNIQUES[kind]
    character_id = character["character_id"] if character else None
    clan_id = character["clan_id"] if character else None
    lineage = sa.and_(
        catalog_entry_available(kind, key),
        sa.true() if include_unreviewed else model.access_reviewed.is_(True),
        _optional_match(model.clan_id, clan_id),
        _optional_match(model.owner_character_id, character_id),
    )
    if kind == "social":
        return lineage
    return sa.and_(lineage, _combat_affinities(character_id))


def public_social_visibility():
    """Permit only public, reviewed definitions when no actor context is supplied."""
    return sa.and_(
        catalog_entry_available("social", SocialTechnique.social_technique_id),
        SocialTechnique.access_reviewed.is_(True),
        SocialTechnique.clan_id.is_(None),
        SocialTechnique.owner_character_id.is_(None),
    )


def _optional_match(column, identifier):
    """Accept an unset restriction or an exact match with the player's character."""
    return column.is_(None) if identifier is None else sa.or_(column.is_(None), column == identifier)


def _combat_affinities(character_id):
    """Limit combat visibility by both an explicit affinity and any chakra control affinity."""
    elements = sa.select(db.CharacterElement.element_id).where(db.CharacterElement.character_id == character_id)
    unavailable_control = sa.exists(
        sa.select(1)
        .select_from(db.StatType)
        .outerjoin(db.Element, db.Element.element_id == db.StatType.element_id)
        .where(
            db.StatType.stat_type_id == CombatTechnique.chakra_control_stat_id,
            db.StatType.element_id.is_not(None),
            db.StatType.element_id.not_in(elements),
            sa.or_(db.Element.kind.is_(None), db.Element.kind.not_in(UNIVERSAL_CONTROL_KINDS)),
        )
        .correlate(CombatTechnique)
    )
    return sa.and_(
        ~unavailable_control,
        sa.or_(CombatTechnique.required_element_id.is_(None), CombatTechnique.required_element_id.in_(elements)),
    )


async def require_access(
    connection, technique_id: int, character_id: int, *, kind="combat", allow_unreviewed=False
) -> None:
    """Require the technique's clan, personal and elemental rules for this character."""
    await require_access_many(connection, [technique_id], character_id, kind=kind, allow_unreviewed=allow_unreviewed)


async def require_access_many(
    connection, technique_ids: Iterable[int], character_id: int, *, kind="combat", allow_unreviewed=False
) -> None:
    """Check every technique against one character snapshot, preserving error order.

    Validation loads catalog requirements, the character and elemental memberships
    once each. The caller owns the transaction in which new links are created.
    """
    identifiers = tuple(dict.fromkeys(technique_ids))
    if not identifiers:
        return
    techniques = await learning_requirements(connection, identifiers, kind=kind)
    character = (
        (
            await connection.execute(
                sa.select(Character.character_id, Character.clan_id).where(Character.character_id == character_id)
            )
        )
        .mappings()
        .one_or_none()
    )
    if character is None:
        raise ApplicationValidationError(copy_text("catalogs.technique_access.require_access.text_01"))
    subject = dict(character)
    if kind == "combat":
        subject["element_ids"] = (
            (
                await connection.execute(
                    sa.select(db.CharacterElement.element_id).where(db.CharacterElement.character_id == character_id)
                )
            )
            .scalars()
            .all()
        )
    for identifier in identifiers:
        technique = techniques.get(identifier)
        if technique is None or (kind == "social" and not allow_unreviewed and not technique["access_reviewed"]):
            raise ApplicationValidationError(copy_text("catalogs.technique_access.require_access.text_01"))
        if error := learning_error(technique, subject):
            raise ApplicationValidationError(error)


async def player_character(connection, user_id: int):
    """Return the player's active character context for personal and lineage restrictions."""
    return (
        (
            await connection.execute(
                sa.select(Character).where(Character.user_id == user_id, Character.status == "active")
            )
        )
        .mappings()
        .one_or_none()
    )


async def visible_entries(connection, actor, rows, *, kind="combat"):
    """Use one policy for search, exact matches and direct-ID access."""
    rows = list(rows)
    if not rows:
        return rows
    _, key = TECHNIQUES[kind]
    ids = [row[key.key] for row in rows]
    allowed = set(
        (
            await connection.execute(sa.select(key).where(key.in_(ids), await visibility(connection, actor, kind=kind)))
        ).scalars()
    )
    return [row for row in rows if row[key.key] in allowed]
