"""Apply character privacy to personal definitions without restricting public orders."""

import sqlalchemy as sa

from sw_bot.application.character_access import visible_character
from sw_bot.database.models import Character, ItemTemplate


def _additional_owner(user_id):
    """Match one complete numeric ID in the validated JSON string array."""
    quoted = sa.literal('"') + sa.cast(user_id, sa.Text) + sa.literal('"')
    return sa.cast(ItemTemplate.additional_user_ids, sa.Text).contains(quoted)


def visibility(actor, *, subject_user_id=None):
    """Expose private templates only to their owner or an authorized current reviewer."""
    if actor.is_superadmin:
        return sa.true()
    own = sa.or_(
        ItemTemplate.owner_user_id == actor.user_id,
        _additional_owner(actor.user_id),
    )
    # Only use a subject obtained after authorizing its request, never a client-supplied owner.
    if subject_user_id is not None:
        own = sa.or_(
            own,
            ItemTemplate.owner_user_id == subject_user_id,
            _additional_owner(subject_user_id),
        )
    reviewed = sa.exists(
        sa.select(1)
        .select_from(Character)
        .where(
            Character.status == "active",
            visible_character(actor),
            sa.or_(
                Character.user_id == ItemTemplate.owner_user_id,
                _additional_owner(Character.user_id),
            ),
        )
    )
    return sa.or_(ItemTemplate.catalog_kind != "unique", own, reviewed)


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
