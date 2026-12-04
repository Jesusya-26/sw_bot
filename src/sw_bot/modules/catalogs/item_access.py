"""Apply character privacy to personal definitions without restricting public orders."""

import sqlalchemy as sa

from sw_bot.application.character_access import visible_character
from sw_bot.database.models import Character, ItemTemplate


def visibility(actor, *, subject_user_id=None):
    """Expose private templates only to their owner or an authorized current reviewer."""
    if actor.is_superadmin:
        return sa.true()
    owners = sa.select(Character.user_id).where(Character.status == "active", visible_character(actor))
    own = ItemTemplate.owner_user_id == actor.user_id
    # Only use a subject obtained after authorizing its request, never a client-supplied owner.
    if subject_user_id is not None:
        own = sa.or_(own, ItemTemplate.owner_user_id == subject_user_id)
    return sa.or_(ItemTemplate.catalog_kind != "unique", own, ItemTemplate.owner_user_id.in_(owners))


async def visible_entries(connection, actor, entries, *, subject_user_id=None):
    """Filter both searches and explicit IDs through the same policy."""
    ids = [entry["item_template_id"] for entry in entries]
    allowed = set(
        (
            await connection.execute(
                sa.select(ItemTemplate.item_template_id).where(
                    ItemTemplate.item_template_id.in_(ids), visibility(actor, subject_user_id=subject_user_id)
                )
            )
        ).scalars()
    )
    return [entry for entry in entries if entry["item_template_id"] in allowed]
