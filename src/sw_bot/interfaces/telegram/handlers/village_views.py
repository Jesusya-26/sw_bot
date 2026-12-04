"""Read-only village navigation with fresh service authorization on every page."""

from aiogram.types import BufferedInputFile, InlineKeyboardButton

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.application.policies import require_village_admin
from sw_bot.interfaces.telegram.controls import number, send, version_number
from sw_bot.interfaces.telegram.dossier_pages import dossier_page
from sw_bot.interfaces.telegram.style import card
from sw_bot.interfaces.telegram.text import in_workspace
from sw_bot.interfaces.telegram.village_view import (
    SECTION_NAMES,
    amount,
    render_entry_body,
    render_missions,
    render_section_item,
    render_village_card,
    village_buttons,
)
from sw_bot.messages import text as copy_text

from .card_media import entity_card

VILLAGE_ACTIONS = frozenset({"vcard", "vsection", "ventry", "vbtypes", "vbfilter", "vbdetail", "vexport"})


# pylint: disable-next=too-many-arguments
async def show_village_card(message, services, telegram_id, village_id=None, private=False, *, page=0):
    """Open the same village overview from the player or administration menu."""
    if private:
        village = await services.villages.get_admin_details(telegram_id=telegram_id, village_id=village_id)
    elif village_id:
        village = await services.villages.get_public_card(telegram_id=telegram_id, village_id=village_id)
    else:
        village = await services.villages.get_my_village(telegram_id=telegram_id)
    if village is None:
        await send(
            message,
            card(copy_text("presentation.main_keyboard.text_02"), copy_text("village_views.show_village_card.text_02")),
        )
        return
    actor = await services.identity.get_actor(telegram_id=telegram_id)
    administrative = actor.is_superadmin or village.village_id in actor.admin_village_ids
    if administrative and not private:
        village = await services.villages.get_admin_details(telegram_id=telegram_id, village_id=village.village_id)
    text, rows = dossier_page(
        render_village_card(village, administrative=administrative),
        context=copy_text("dossier_view._overview.text_02"),
        page=page,
        callback=f"sw:vcard:{village.village_id}",
    )
    rows.extend(village_buttons(village, administrative=administrative))
    presentation = {}
    if in_workspace() and administrative:
        fields = (
            "full_name",
            "leader_name",
            "active_characters",
            "shinobi_capacity",
            "team_count",
            "budget_enabled",
            "budget_ryo",
            "buildings_enabled",
            "building_counts",
            "farm_count",
            "mine_count",
            "awareness",
            "description",
        )
        presentation["workspace_view"] = {
            "kind": "village",
            "id": str(village.village_id),
            "name": village.name,
            **{key: village.data.get(key) for key in fields},
        }
    await send(message, text, rows, **presentation)


# pylint: disable-next=too-many-arguments,too-many-positional-arguments,too-many-locals
async def _section(message, services, telegram_id, village_id, section, cursor, building_type_id=None):
    """Open the selected village section within the viewer's access scope."""
    village = await services.villages.get_public_card(telegram_id=telegram_id, village_id=village_id)
    rows = []
    if section == "missions":
        village = await services.villages.get_admin_details(telegram_id=telegram_id, village_id=village_id)
        body = render_missions(village.data.get("mission_statistics", []))
        rows.append([(copy_text("mission_views.show_missions.text_04"), "sw:missions:mine:0")])
    else:
        options = {"building_type_id": building_type_id} if section == "buildings" else {}
        result = await services.villages.get_section(
            telegram_id=telegram_id, village_id=village_id, section=section, cursor=cursor, limit=8, **options
        )
        items = result["items"]
        body = "\n\n".join(render_section_item(section, item) for item in items) or copy_text(
            "village_management._list.text_06"
        )
        if section == "map":
            scope = (
                copy_text("village_views._section.text_03")
                if result.get("visibility") != "public"
                else copy_text("village_view.village_buttons.text_01")
            )
            body = copy_text("village_views._section.text_05", scope=scope, body=body)
        if section == "treasury":
            balance = result.get("budget_ryo")
            heading = (
                copy_text("village_views._section.text_06", value=amount(balance))
                if balance is not None
                else copy_text("village_view.amount.text_01")
            )
            body = copy_text("village_views._section.text_08", heading=heading) + body
        actor = await services.identity.get_actor(telegram_id=telegram_id)
        administrative = actor.is_superadmin or village_id in actor.admin_village_ids
        for item in items:
            if section in {"teams", "organizations", "documents", "buildings", "map"}:
                target_section = "buildings" if section == "map" else section
                suffix = "" if target_section == "buildings" else ":0"
                rows.append([(item["name"][:70], f"sw:ventry:{village_id}:{target_section}:{item['id']}{suffix}")])
            elif section == "shinobi":
                if item.get("can_open_dossier"):
                    rows.append([(item["name"][:70], f"sw:char:{item['id']}")])
                elif item.get("profile_url"):
                    rows.append([InlineKeyboardButton(text=item["name"][:70], url=item["profile_url"])])
        pages = []
        page_callback = (
            f"sw:vbfilter:{village_id}:{building_type_id or 0}"
            if section == "buildings"
            else f"sw:vsection:{village_id}:{section}"
        )
        if cursor:
            pages.append((copy_text("attachments.show_gallery.text_01"), f"{page_callback}:{max(0, cursor - 8)}"))
        if result.get("has_more"):
            pages.append((copy_text("attachments.show_gallery.text_02"), f"{page_callback}:{result['next_cursor']}"))
        if pages:
            rows.append(pages)
        if section == "buildings" and administrative:
            rows.append([(copy_text("village_views._section.text_11"), f"sw:vbtypes:{village_id}:0")])
            if building_type_id is not None:
                rows.append([(copy_text("village_views._section.text_12"), f"sw:vbfilter:{village_id}:0:0")])
        if administrative and section in {"teams", "organizations", "documents", "buildings"}:
            rows.append(
                [
                    (
                        copy_text("inventory_effects.InventoryEffectPresenter.effect.text_01"),
                        f"sw:vmnew:{village_id}:{section}",
                    )
                ]
            )
    rows.append([(copy_text("village_management._home.text_02"), f"sw:village:{village_id}:0")])
    await send(message, card(f"{village.name} · {SECTION_NAMES[section]}", body), rows)


# pylint: disable-next=too-many-arguments,too-many-positional-arguments
async def _entry(message, services, telegram_id, village_id, section, entry_id, page):
    # The domain service checks village membership and private-document access again.
    """Show one record from the current village section."""
    entry = await services.villages.get_entry(
        telegram_id=telegram_id, village_id=village_id, section=section, entry_id=entry_id
    )
    body = render_entry_body(section, entry)
    text, rows = dossier_page(
        card(entry["name"], body),
        context=copy_text("dossier_view._overview.text_02"),
        page=page,
        callback=f"sw:ventry:{village_id}:{section}:{entry_id}",
    )
    actor = await services.identity.get_actor(telegram_id=telegram_id)
    if actor.is_superadmin or village_id in actor.admin_village_ids:
        rows.append([(copy_text("village_views._entry.text_02"), f"sw:vmedit:{village_id}:{section}:{entry_id}")])
    if section == "buildings":
        rows.append(
            [(copy_text("village_management_fields.text_10"), f"sw:vbdetail:{village_id}:{entry_id}:description:0")]
        )
        if actor.is_superadmin or village_id in actor.admin_village_ids:
            if entry.get("building_type_code") == "operational":
                rows.append(
                    [
                        (
                            copy_text("village_view.render_entry_body.text_05"),
                            f"sw:vbdetail:{village_id}:{entry_id}:staff:0",
                        )
                    ]
                )
            rows.append([(copy_text("village_views._entry.text_05"), f"sw:vbdetail:{village_id}:{entry_id}:map:0")])
        rows.append([(copy_text("navigation.character_card.text_05"), f"sw:gallery:b:{entry_id}")])
    rows.extend(
        [
            [(copy_text("form_catalog_admin.show_card.text_04"), f"sw:vsection:{village_id}:{section}:0")],
            [(copy_text("village_management._home.text_02"), f"sw:village:{village_id}:0")],
        ]
    )
    if section == "buildings":
        async with entity_card(
            services,
            telegram_id,
            "building",
            entry_id,
            view_callback=f"sw:ventry:{village_id}:buildings:{entry_id}:{page}",
        ):
            await send(message, text, rows)
    else:
        await send(message, text, rows)


async def _building_types(message, services, telegram_id, village_id, cursor):
    """List the building categories available in the selected village."""
    result = await services.villages.get_building_types(
        telegram_id=telegram_id, village_id=village_id, cursor=cursor, limit=8
    )
    rows = [[(item["name"][:70], f"sw:vbfilter:{village_id}:{item['id']}:0")] for item in result["items"]]
    pages = []
    if cursor:
        pages.append((copy_text("attachments.show_gallery.text_01"), f"sw:vbtypes:{village_id}:{max(0, cursor - 8)}"))
    if result.get("has_more"):
        pages.append(
            (copy_text("attachments.show_gallery.text_02"), f"sw:vbtypes:{village_id}:{result['next_cursor']}")
        )
    if pages:
        rows.append(pages)
    rows.extend(
        [
            [(copy_text("village_views._section.text_12"), f"sw:vbfilter:{village_id}:0:0")],
            [(copy_text("village_views._building_types.text_04"), f"sw:vsection:{village_id}:buildings:0")],
        ]
    )
    body = (
        copy_text("village_views._building_types.text_05")
        if result["items"]
        else copy_text("village_views._building_types.text_06")
    )
    await send(message, card(copy_text("village_views._building_types.text_07"), body), rows)


async def _building_detail(message, services, telegram_id, village_id, entry_id, field, page):
    """Open lore, operational staff or map placement inside the same building card."""
    entry = await services.villages.get_entry(
        telegram_id=telegram_id, village_id=village_id, section="buildings", entry_id=entry_id
    )
    if field == "description":
        body, title = entry.get("body") or copy_text("village_views._building_detail.text_01"), copy_text(
            "village_management_fields.text_10"
        )
    else:
        require_village_admin(await services.identity.get_actor(telegram_id=telegram_id), village_id)
        if field == "staff":
            if entry.get("building_type_code") != "operational":
                raise ApplicationValidationError(copy_text("village_views._building_detail.text_03"))
            title = copy_text("village_view.render_entry_body.text_05")
            body = "\n".join(
                f"• {member['name']}" + (f" · {member['role']}" if member.get("role") else "")
                for member in entry.get("members", [])
            ) or copy_text("village_view.render_entry_body.text_06")
        else:
            title = copy_text("village_views._entry.text_05")
            body = (
                copy_text("village_views._building_detail.text_07", map_x=entry["map_x"], map_y=entry["map_y"])
                if entry.get("map_x") is not None
                else copy_text("village_views._building_detail.text_08")
            )
    text, rows = dossier_page(
        card(f"{entry['name']} · {title}", body),
        context=copy_text("village_views._building_detail.text_09"),
        page=page,
        callback=f"sw:vbdetail:{village_id}:{entry_id}:{field}",
    )
    rows.append([(copy_text("attachments._back.text_03"), f"sw:ventry:{village_id}:buildings:{entry_id}")])
    async with entity_card(
        services, telegram_id, "building", entry_id, view_callback=f"sw:vbdetail:{village_id}:{entry_id}:{field}:{page}"
    ):
        await send(message, text, rows)


async def handle_village_callback(message, services, telegram_id, action, parts):
    """Route bounded identifiers and refresh authorization for each projection."""
    if action not in VILLAGE_ACTIONS:
        return False
    if action == "vexport" and len(parts) in {1, 2}:
        village_id = number(parts[0])
        village = await services.villages.get_admin_details(telegram_id=telegram_id, village_id=village_id)
        if len(parts) == 1:
            await send(
                message,
                card(copy_text("vexport.button"), copy_text("vexport.prompt")),
                [
                    [("PDF", f"sw:vexport:{village_id}:pdf"), ("JSON", f"sw:vexport:{village_id}:json")],
                    [(copy_text("village_management._home.text_02"), f"sw:vcard:{village_id}:0")],
                ],
            )
        else:
            exported = await services.village_exports.export(
                telegram_id=telegram_id, village_id=village_id, file_format=parts[1]
            )
            await message.answer_document(
                BufferedInputFile(exported.content, filename=exported.file_name),
                caption=copy_text("vexport.caption", name=village.name),
                parse_mode=None,
            )
    elif action == "vcard" and len(parts) == 2:
        await show_village_card(message, services, telegram_id, number(parts[0]), page=version_number(parts[1]))
    elif action == "vbdetail" and len(parts) == 4 and parts[2] in {"description", "staff", "map"}:
        await _building_detail(
            message, services, telegram_id, number(parts[0]), number(parts[1]), parts[2], version_number(parts[3])
        )
    elif action == "vsection" and len(parts) == 3 and parts[1] in SECTION_NAMES:
        await _section(message, services, telegram_id, number(parts[0]), parts[1], version_number(parts[2]))
    elif action == "vbtypes" and len(parts) == 2:
        await _building_types(message, services, telegram_id, number(parts[0]), version_number(parts[1]))
    elif action == "vbfilter" and len(parts) == 3:
        await _section(
            message,
            services,
            telegram_id,
            number(parts[0]),
            "buildings",
            version_number(parts[2]),
            building_type_id=version_number(parts[1]) or None,
        )
    elif (
        action == "ventry" and len(parts) in {3, 4} and parts[1] in {"teams", "organizations", "buildings", "documents"}
    ):
        await _entry(
            message,
            services,
            telegram_id,
            number(parts[0]),
            parts[1],
            number(parts[2]),
            version_number(parts[3]) if len(parts) == 4 else 0,
        )
    else:
        raise ValueError("invalid village navigation")
    return True
