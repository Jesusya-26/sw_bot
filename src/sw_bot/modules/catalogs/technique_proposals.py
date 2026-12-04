"""Validate the catalog definition attached to a new dossier technique."""

import sqlalchemy as sa

from sw_bot.application.character_access import visible_character
from sw_bot.application.errors import ApplicationValidationError
from sw_bot.database import models as db
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.admin_contract import normalize_definition
from sw_bot.modules.catalogs.admin_storage import validate_references
from sw_bot.modules.catalogs.element_controls import required_control_id

TECHNIQUE_KINDS = ("combat", "social")


async def normalize_technique_proposal(connection, actor, kind, reference, source, supplied):
    """Use the same field contract as catalog administration, with dossier-relative ownership."""
    values = {key: value for key, value in source.items() if value is not None}
    values.update(supplied)
    values.setdefault("name", reference)
    owner_dossier = values.pop("owner_dossier", False)
    if not isinstance(owner_dossier, bool) or (owner_dossier and values.get("owner_character_id") is not None):
        raise ApplicationValidationError(copy_text("technique_proposal.owner_choice"))
    values.setdefault("access_reviewed", False)
    if values["access_reviewed"] is True and not (actor and actor.is_superadmin):
        raise ApplicationValidationError(copy_text("technique_proposal.publish_denied"))
    if kind == "combat":
        control = values.get("chakra_control_stat_id")
        control_name = values.pop("chakra_control_name", None)
        if "chakra_control_stat_id" in supplied and "chakra_control_name" not in supplied:
            control_name = None
        values["chakra_control_stat_id"] = await required_control_id(connection, control, control_name)
    definition = normalize_definition(kind, {"fields": values})
    await validate_references(connection, kind, definition)
    fields = definition["fields"]
    if actor and not actor.is_superadmin:
        await _require_visible_characters(connection, actor, fields)
    return {**fields, "owner_dossier": True} if owner_dossier else fields


async def _require_visible_characters(connection, actor, fields):
    """Require each referenced owner or author to be visible to the submitting actor."""
    ids = {value for key in ("owner_character_id", "author_character_id") if (value := fields.get(key)) is not None}
    if not ids:
        return
    visible = (
        await connection.execute(
            sa.select(db.Character.character_id).where(db.Character.character_id.in_(ids), visible_character(actor))
        )
    ).scalars()
    if ids != set(visible):
        raise ApplicationValidationError(copy_text("technique_proposal.character_denied"))
