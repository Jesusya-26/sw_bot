"""Readable mission lists and current mission cards."""

from sw_bot.interfaces.telegram.controls import send
from sw_bot.interfaces.telegram.style import card
from sw_bot.interfaces.telegram.text import in_workspace
from sw_bot.messages import text as copy_text
from sw_bot.modules.missions.contracts import KINDS, RESULTS, STATUSES

from .card_media import entity_card


async def show_missions(message, services, telegram_id, view="current", offset=0):
    """List the missions available to the current actor in the requested view."""
    missions = await services.missions.list_missions(telegram_id=telegram_id, view=view, offset=offset)
    rows = [
        [
            (
                f"{mission.data['title']} [{mission.data['mission_rank']}] · "
                f"{len(mission.participants)}/{mission.data['max_participants']}",
                f"sw:mission:{mission.mission_id}",
            )
        ]
        for mission in missions
    ]
    if len(missions) == 10:
        rows.append([(copy_text("dossier_pages.dossier_page.text_02"), f"sw:missions:{view}:{offset + 10}")])
    if offset:
        rows.append([(copy_text("dossier_pages.dossier_page.text_01"), f"sw:missions:{view}:{max(0, offset - 10)}")])
    rows.append(
        [
            (copy_text("mission_views.show_missions.text_03"), "sw:missions:current:0"),
            (copy_text("mission_views.show_missions.text_04"), "sw:missions:mine:0"),
        ]
    )
    rows.append([(copy_text("mission_views.show_missions.text_05"), "sw:missions:free:0")])
    actor = await services.identity.get_actor(telegram_id=telegram_id)
    if actor.is_superadmin or actor.admin_village_ids:
        rows.extend(
            [
                [
                    (copy_text("mission_views.show_missions.text_06"), "sw:missions:admin:0"),
                    (copy_text("form_missions.message_mission.text_06"), "sw:mnew"),
                ],
                [(copy_text("presentation.main_keyboard.text_05"), "sw:admin")],
            ]
        )
    if not in_workspace():
        own = await services.character_queries.get_current(telegram_id=telegram_id)
        if own is not None:
            rows.append([(copy_text("presentation.main_keyboard.text_01"), f"sw:char:{own.character_id}")])
    titles = {
        "current": copy_text("mission_views.show_missions.text_10"),
        "mine": copy_text("mission_views.show_missions.text_04"),
        "free": copy_text("mission_views.show_missions.text_05"),
        "admin": copy_text("mission_views.show_missions.text_06"),
    }
    presentation = {}
    if in_workspace() and view == "admin":
        presentation["workspace_view"] = {
            "kind": "missions",
            "offset": offset,
            "entries": [
                {
                    "id": str(mission.mission_id),
                    "title": mission.data["title"],
                    "rank": mission.data["mission_rank"],
                    "village": mission.data.get("village_name"),
                    "status": STATUSES.get(mission.data.get("status")),
                    "participants": len(mission.participants),
                    "capacity": mission.data["max_participants"],
                }
                for mission in missions
            ],
        }
    await send(
        message,
        card(
            titles[view],
            (
                copy_text("mission_views.show_missions.text_14")
                if missions
                else copy_text("mission_views.show_missions.text_15")
            ),
        ),
        rows,
        **presentation,
    )


# pylint: disable-next=too-many-branches
async def mission_card(message, services, telegram_id, mission_id):
    """Display a mission and the actions available in its current state."""
    mission = await services.missions.get_mission(telegram_id=telegram_id, mission_id=mission_id)
    data = mission.data
    text = copy_text(
        "mission_views.mission_card.text_01",
        mission_rank=data["mission_rank"],
        value=KINDS[data["mission_kind"]],
        village_name=data["village_name"],
        value_2=STATUSES[data["status"]],
        value_3=len(mission.participants),
        max_participants=data["max_participants"],
    )
    if data.get("published_at"):
        text += copy_text("mission_views.mission_card.text_02") + (
            copy_text("mission_views.mission_card.text_03")
            if data["publication_audience"] == "all"
            else copy_text("mission_views.mission_card.text_04")
        )
    if data.get("pending_applications"):
        text += copy_text("mission_views.mission_card.text_05", pending_applications=data["pending_applications"])
    if data.get("description"):
        text += "\n\n" + data["description"]
    if mission.participants:
        text += copy_text("mission_views.mission_card.text_06") + "\n".join(
            f"• {part['name']}" for part in mission.participants
        )
    if data["status"] in {"completed", "failed"}:
        text += copy_text("mission_views.mission_card.text_07", value=RESULTS[data["result"]])
        if mission.can_manage:
            text += copy_text("mission_views.mission_card.text_08", total_reward_ryo=data["total_reward_ryo"])
    if data.get("cancellation_reason"):
        text += copy_text("mission_views.mission_card.text_09") + data["cancellation_reason"]
    rows = []
    member = any(part["character_id"] == mission.my_character_id for part in mission.participants)
    revision = data["revision"]
    if data["status"] == "planned":
        if mission.can_manage:
            rows.extend(
                [
                    [(copy_text("form_missions.choose_mission.text_12"), f"sw:massign:{mission_id}:{revision}")],
                    [
                        (copy_text("mission_views.mission_card.text_11"), f"sw:mpublish:{mission_id}:{revision}"),
                        (
                            copy_text("form_missions.handle_mission_callback.text_08"),
                            f"sw:mstart:{mission_id}:{revision}",
                        ),
                    ],
                ]
            )
        pending_join = data.get("my_pending_join_request_id")
        if pending_join:
            rows.append([(copy_text("missions.my_pending_join"), f"sw:req:{pending_join}")])
        elif (
            data.get("is_free")
            and data.get("published_at")
            and mission.my_character_id
            and not member
            and len(mission.participants) < data["max_participants"]
        ):
            rows.append([(copy_text("mission_views.mission_card.text_13"), f"sw:mjoin:{mission_id}:{revision}")])
    if member and data["status"] == "in_progress":
        rows.append([(copy_text("form_missions._report_confirmation.text_03"), f"sw:mreport:{mission_id}:{revision}")])
    if mission.can_manage and data["status"] == "planned" and mission.participants:
        rows.append([(copy_text("mission_views.mission_card.text_15"), f"sw:mteam:{mission_id}:{revision}")])
    if mission.can_manage and data["status"] in {"planned", "in_progress"}:
        rows.append([(copy_text("form_missions.message_mission.text_11"), f"sw:mcancel:{mission_id}:{revision}")])
    if mission.can_manage:
        rows.append([(copy_text("mission_views.mission_card.text_17"), f"sw:files:m:{mission_id}:image:0")])
    rows.extend(
        [
            [(copy_text("presentation.main_keyboard.text_03"), "sw:requests:0")],
            [(copy_text("mission_views.mission_card.text_19"), "sw:missions:current:0")],
        ]
    )
    async with entity_card(services, telegram_id, "mission", mission_id, view_callback=f"sw:mission:{mission_id}"):
        presentation = {}
        if in_workspace() and mission.can_manage:
            presentation["workspace_view"] = {
                "kind": "mission",
                "id": str(mission_id),
                "revision": data["revision"],
                "title": data["title"],
                "description": data.get("description") or "",
                "mission_rank": data["mission_rank"],
                "mission_kind": KINDS[data["mission_kind"]],
                "village": data["village_name"],
                "status": STATUSES[data["status"]],
                "max_participants": data["max_participants"],
                "participants": [person["name"] for person in mission.participants],
                "roster": [
                    {"id": str(person["character_id"]), "name": person["name"]} for person in mission.participants
                ],
                "village_publication": data["village_id"] is not None,
                "reporter": str(mission.my_character_id) if member else None,
                "pending": data.get("pending_applications", 0),
                "editable": data["status"] == "planned",
                "deletable": data["status"] != "in_progress",
                "published": bool(data.get("published_at")),
                "result": RESULTS.get(data.get("result")) if data["status"] in {"completed", "failed"} else None,
                "reward": data["total_reward_ryo"] if data["status"] in {"completed", "failed"} else None,
                "cancellation_reason": data.get("cancellation_reason"),
            }
        await send(message, card(data["title"], text, icon=copy_text("icons.mission")), rows, **presentation)
