"""Authorize reading non-public mechanics independently of dossier and catalog visibility."""

import sqlalchemy as sa

from sw_bot.database import models as db


def public_definition(row):
    """Keep general-purpose catalog lookups free of hidden mechanics."""
    return {key: value for key, value in row.items() if key != "hidden_mechanics"}


async def visible_mechanics(connection, actor, kind, definition):
    """Read hidden mechanics for owners and administrators with village access."""
    mechanics = definition.get("hidden_mechanics")
    if not mechanics or kind not in {"clan", "element"}:
        return None
    if kind == "element" and definition.get("kind") != "kekkei_genkai" and not definition.get("is_dojutsu"):
        return None
    if actor.is_superadmin:
        return mechanics
    character = db.Character
    members = sa.select(character.user_id, character.village_id).where(character.status == "active")
    if kind == "clan":
        members = members.where(character.clan_id == definition["clan_id"])
        village = definition["village_id"]
        if actor.admin_village_ids and (village is None or village in actor.admin_village_ids):
            return mechanics
    else:
        members = members.join(db.CharacterElement, db.CharacterElement.character_id == character.character_id).where(
            db.CharacterElement.element_id == definition["element_id"]
        )
        if actor.admin_village_ids:
            code = definition["code"]
            affiliations = (
                await connection.execute(
                    sa.select(db.Clan.village_id, db.Clan.related_elements).where(
                        sa.or_(db.Clan.village_id.is_(None), db.Clan.village_id.in_(actor.admin_village_ids))
                    )
                )
            ).all()
            if any(
                entry == code or isinstance(entry, dict) and entry.get("code") == code
                for _, entries in affiliations
                for entry in entries or ()
            ):
                return mechanics
            members = members.where(
                sa.or_(character.user_id == actor.user_id, character.village_id.in_(actor.admin_village_ids))
            )
            return mechanics if (await connection.execute(members.limit(1))).first() else None
    owner = await connection.execute(members.where(character.user_id == actor.user_id).limit(1))
    return mechanics if owner.first() else None
