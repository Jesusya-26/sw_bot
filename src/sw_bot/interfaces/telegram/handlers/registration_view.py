"""Render the registration evidence shown to players and reviewers."""

from sw_bot.messages import text as copy_text
from sw_bot.modules.characters.profile_links import first_origin_post

BONUS_TITLES = {
    "stats": copy_text("registration.text_01"),
    "genome": copy_text("display_values.text_19"),
    "talent": copy_text("presentation.text_36"),
}


async def registration_description(services, telegram_id, data):
    """Render proof links with catalog names instead of internal registration identifiers."""
    village = await services.catalogs.get_entry(telegram_id=telegram_id, kind="village", entry_id=data["village_id"])
    lines = [
        copy_text("registration.registration_description.text_01", name=village["name"]),
        copy_text("registration.registration_description.text_02", questionnaire_url=data["questionnaire_url"]),
    ]
    if data.get("clan_id") is not None:
        clan = await services.catalogs.get_entry(telegram_id=telegram_id, kind="clan", entry_id=data["clan_id"])
        lines.append(
            copy_text("registration.description_role", name=clan["name"])
            if clan.get("affiliation_kind") == "role"
            else copy_text("registration.registration_description.text_03", name=clan["name"])
        )
        if clan.get("village_id") not in (None, data["village_id"]):
            lines.append(copy_text("registration.foreign_origin"))
    else:
        bonus = data.get("clanless_bonus_kind")
        lines.append(copy_text("registration.registration_description.text_04"))
        lines.append(
            copy_text("registration.registration_description.text_05")
            + (BONUS_TITLES[bonus].lower() if bonus else copy_text("registration.registration_description.text_06"))
        )
    link = first_origin_post(data.get("origin_post_urls"))
    lines.append(
        copy_text("registration.registration_description.text_07", url=link)
        if link
        else copy_text("registration.registration_description.text_08")
    )
    return "\n\n".join(lines)
