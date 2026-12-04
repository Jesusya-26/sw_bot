"""Persistent mission creation, assignment, publication and participant reports."""

from copy import deepcopy

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.interfaces.telegram.controls import number, version_number
from sw_bot.messages import text as copy_text
from sw_bot.modules.missions.contracts import KINDS, RESULTS, capacity, reward
from sw_bot.modules.missions.contracts import text as mission_text
from sw_bot.modules.workflow.contracts import normalize_post_url

from .mission_common import _choose, _input
from .mission_review import _review_choice, _save_participant, mission_results, mission_review_card
from .mission_views import mission_card, show_missions
from .navigation import request_card

__all__ = [
    "MISSION_ACTIONS",
    "handle_mission_callback",
    "choose_mission",
    "message_mission",
    "mission_review_card",
    "show_missions",
    "mission_card",
]

MISSION_ACTIONS = frozenset(
    {"missions", "mission", "mnew", "massign", "mstart", "mpublish", "mjoin", "mreport", "mcancel", "mresults", "mteam"}
)


async def _roster_choices(message, services, telegram_id, data, previous=None, offset=0):
    """Page current members, including those who can no longer start a mission."""
    mission = await services.missions.get_mission(telegram_id=telegram_id, mission_id=data["mission_id"])
    if not mission.can_manage or mission.data["status"] != "planned":
        raise ConflictError(copy_text("form_missions._roster_choices.text_01"))
    options = [(part["name"], part["character_id"]) for part in mission.participants[offset : offset + 10]]
    if offset:
        options.append((copy_text("dossier_pages.dossier_page.text_01"), {"offset": max(0, offset - 10)}))
    if len(mission.participants) > offset + 10:
        options.append((copy_text("dossier_pages.dossier_page.text_02"), {"offset": offset + 10}))
    await _choose(
        message,
        services,
        telegram_id,
        {**data, "action": "roster_member"},
        copy_text("form_missions._roster_choices.text_04"),
        options,
        previous,
    )


# pylint: disable-next=too-many-arguments,too-many-positional-arguments
async def _assignment_choices(message, services, telegram_id, data, previous=None, offset=0):
    """Offer mission assignments allowed by the current participant state."""
    candidates = await services.missions.list_assignment_candidates(
        telegram_id=telegram_id, mission_id=data["mission_id"], offset=offset
    )
    options = [(row["name"], {"character_id": row["character_id"]}) for row in candidates]
    if len(candidates) == 10:
        options.append((copy_text("dossier_pages.dossier_page.text_02"), {"offset": offset + 10}))
    await _choose(
        message,
        services,
        telegram_id,
        {**data, "action": "replace_candidate" if "removed_id" in data else "assign"},
        (
            copy_text("form_missions._assignment_choices.text_02")
            if candidates
            else copy_text("form_missions._assignment_choices.text_03")
        ),
        options,
        previous,
    )


# One branch per public callback keeps the Telegram action contract visible.
# pylint: disable-next=too-many-branches
async def handle_mission_callback(message, services, telegram_id, action, parts):
    """Route mission navigation and start persistent action confirmations."""
    if action not in MISSION_ACTIONS:
        return False
    if action == "missions":
        if len(parts) == 1 and parts[0].isdigit():
            await services.character_queries.get_dossier(
                telegram_id=telegram_id, character_id=number(parts[0]), sections=()
            )
            parts = []
        await show_missions(
            message, services, telegram_id, parts[0] if parts else "current", int(parts[1]) if len(parts) > 1 else 0
        )
        return True
    if action == "mnew":
        actor = await services.identity.get_actor(telegram_id=telegram_id)
        villages = await services.catalogs.search_entries(telegram_id=telegram_id, kind="village", limit=50)
        values = [
            (row["name"], row["village_id"])
            for row in villages
            if actor.is_superadmin or row["village_id"] in actor.admin_village_ids
        ]
        if actor.is_superadmin:
            values.insert(0, (copy_text("form_missions.handle_mission_callback.text_01"), None))
        if not values:
            raise ApplicationValidationError(copy_text("form_missions.handle_mission_callback.text_02"))
        await _choose(
            message,
            services,
            telegram_id,
            {"action": "create_village"},
            copy_text("form_missions.handle_mission_callback.text_03"),
            values,
        )
        return True
    if action == "mresults":
        await mission_results(message, services, telegram_id, number(parts[0]), int(parts[1]) if len(parts) > 1 else 0)
        return True
    mission_id = number(parts[0])
    if action == "mission":
        await mission_card(message, services, telegram_id, mission_id)
        return True
    mission = await services.missions.get_mission(telegram_id=telegram_id, mission_id=mission_id)
    revision = version_number(parts[1]) if len(parts) > 1 else mission.data["revision"]
    data = {"mission_id": mission_id, "revision": revision}
    if action == "mteam":
        await _roster_choices(message, services, telegram_id, data)
        return True
    if action == "massign":
        await _assignment_choices(message, services, telegram_id, data)
    elif action == "mpublish":
        actor = await services.identity.get_actor(telegram_id=telegram_id)
        values = (
            [(copy_text("form_missions.handle_mission_callback.text_04"), "village")]
            if mission.data["village_id"] is not None
            else []
        )
        if actor.is_superadmin:
            values.append((copy_text("form_missions.handle_mission_callback.text_05"), "all"))
        await _choose(
            message,
            services,
            telegram_id,
            {**data, "action": "publish_audience"},
            copy_text("form_missions.handle_mission_callback.text_06"),
            values,
        )
    elif action == "mstart":
        await _choose(
            message,
            services,
            telegram_id,
            {**data, "action": "start"},
            copy_text("form_missions.handle_mission_callback.text_07"),
            [(copy_text("form_missions.handle_mission_callback.text_08"), True)],
        )
    elif action == "mjoin":
        await _choose(
            message,
            services,
            telegram_id,
            {**data, "action": "join", "character_id": mission.my_character_id},
            copy_text("form_missions.handle_mission_callback.text_09"),
            [(copy_text("form_effects._change_confirmation.text_04"), True)],
        )
    elif action == "mcancel":
        await _input(
            message,
            services,
            telegram_id,
            data,
            "cancel_reason",
            copy_text("form_missions.handle_mission_callback.text_11"),
        )
    elif action == "mreport":
        if not mission.my_character_id or not any(
            part["character_id"] == mission.my_character_id for part in mission.participants
        ):
            raise ApplicationValidationError(copy_text("form_missions.handle_mission_callback.text_12"))
        await _choose(
            message,
            services,
            telegram_id,
            {**data, "action": "report_result", "character_id": mission.my_character_id},
            copy_text("form_missions.handle_mission_callback.text_13"),
            [(RESULTS[value], value) for value in ("success", "failure", "mixed")],
        )
    return True


async def choose_mission(message, services, telegram_id, state, value):
    """Advance a versioned mission form after an explicit button choice."""
    action = state.payload["action"]
    if action in {"roster_member", "roster_operation", "replace_candidate", "remove_confirm", "replace_confirm"}:
        await _choose_roster(message, services, telegram_id, state, value)
    elif action in {"create_village", "create_kind", "create_rank", "create_confirm"}:
        await _choose_creation(message, services, telegram_id, state, value)
    else:
        await _choose_assignment_or_report(message, services, telegram_id, state, value)


async def _choose_roster(message, services, telegram_id, state, value):
    """Update a planned roster or present the next confirmation step."""
    data = deepcopy(state.payload)
    action = data["action"]
    if action == "roster_member":
        if isinstance(value, dict):
            await _roster_choices(message, services, telegram_id, data, state, value["offset"])
        else:
            await _choose(
                message,
                services,
                telegram_id,
                {**data, "removed_id": value, "action": "roster_operation"},
                copy_text("form_missions.choose_mission.text_01"),
                [
                    (copy_text("form_missions.choose_mission.text_02"), "remove"),
                    (copy_text("form_missions.choose_mission.text_03"), "replace"),
                ],
                state,
            )
    elif action == "roster_operation":
        if value == "replace":
            await _assignment_choices(message, services, telegram_id, data, state)
        else:
            await _choose(
                message,
                services,
                telegram_id,
                {**data, "action": "remove_confirm"},
                copy_text("form_missions.choose_mission.text_04"),
                [(copy_text("form_missions.choose_mission.text_05"), True)],
                state,
            )
    elif action == "replace_candidate":
        if "offset" in value:
            await _assignment_choices(message, services, telegram_id, data, state, value["offset"])
        else:
            await _choose(
                message,
                services,
                telegram_id,
                {**data, "replacement_id": value["character_id"], "action": "replace_confirm"},
                copy_text("form_missions.choose_mission.text_06"),
                [(copy_text("form_missions.choose_mission.text_07"), True)],
                state,
            )
    elif action in {"remove_confirm", "replace_confirm"}:
        arguments = {
            "telegram_id": telegram_id,
            "mission_id": data["mission_id"],
            "character_id": data["removed_id"],
            "expected_revision": data["revision"],
        }
        if action == "replace_confirm":
            await services.missions.replace_participant(**arguments, replacement_character_id=data["replacement_id"])
        else:
            await services.missions.remove_participant(**arguments)
        await _finish(message, services, telegram_id, data["mission_id"])


async def _choose_creation(message, services, telegram_id, state, value):
    """Collect and confirm details for a new mission."""
    data = deepcopy(state.payload)
    action = data["action"]
    if action == "create_village":
        await _input(
            message,
            services,
            telegram_id,
            {"village_id": value},
            "title",
            copy_text("form_missions.choose_mission.text_08"),
            state,
        )
    elif action == "create_kind":
        await _choose(
            message,
            services,
            telegram_id,
            {**data, "mission_kind": value, "action": "create_rank"},
            copy_text("form_missions.choose_mission.text_09"),
            [(rank, rank) for rank in ("D", "C", "B", "A", "S")],
            state,
        )
    elif action == "create_rank":
        await _input(
            message,
            services,
            telegram_id,
            {**data, "mission_rank": value},
            "capacity",
            copy_text("form_missions.choose_mission.text_10"),
            state,
        )
    elif action == "create_confirm":
        mission = await services.missions.create_mission(
            telegram_id=telegram_id,
            village_id=data["village_id"],
            title=data["title"],
            description=data["description"],
            mission_rank=data["mission_rank"],
            max_participants=data["max_participants"],
            mission_kind=data.get("mission_kind", "ordinary"),
            submission_key=f"telegram:{state.draft_id}",
        )
        await _finish(message, services, telegram_id, mission.mission_id)


async def _choose_assignment_or_report(message, services, telegram_id, state, value):
    """Advance a mission that already exists or resume its request review."""
    data = deepcopy(state.payload)
    action = data["action"]
    if action == "assign":
        if "offset" in value:
            await _assignment_choices(message, services, telegram_id, data, state, value["offset"])
        else:
            await _choose(
                message,
                services,
                telegram_id,
                {**data, "action": "assign_confirm", "character_id": value["character_id"]},
                copy_text("form_missions.choose_mission.text_11"),
                [(copy_text("form_missions.choose_mission.text_12"), True)],
                state,
            )
    elif action == "assign_confirm":
        await services.missions.assign_participant(
            telegram_id=telegram_id,
            mission_id=data["mission_id"],
            character_id=data["character_id"],
            expected_revision=data["revision"],
        )
        await _finish(message, services, telegram_id, data["mission_id"])
    elif action == "publish_audience":
        audience = (
            copy_text("form_missions.choose_mission.text_13")
            if value == "all"
            else copy_text("form_missions.choose_mission.text_14")
        )
        await _choose(
            message,
            services,
            telegram_id,
            {**data, "action": "publish", "audience": value},
            copy_text("form_missions.choose_mission.text_15", audience=audience),
            [(copy_text("form_missions.choose_mission.text_16"), True)],
            state,
        )
    elif action == "publish":
        await services.missions.publish_mission(
            telegram_id=telegram_id,
            mission_id=data["mission_id"],
            audience=data["audience"],
            expected_revision=data["revision"],
        )
        await _finish(message, services, telegram_id, data["mission_id"])
    elif action == "start":
        await services.missions.start_mission(
            telegram_id=telegram_id, mission_id=data["mission_id"], expected_revision=data["revision"]
        )
        await _finish(message, services, telegram_id, data["mission_id"])
    elif action == "join":
        request = await services.missions.request_participation(
            telegram_id=telegram_id,
            mission_id=data["mission_id"],
            character_id=data["character_id"],
            submission_key=f"telegram:{state.draft_id}",
            recipient_user_ids=data.get("recipient_user_ids"),
        )
        await services.conversations.clear(telegram_id=telegram_id)
        await request_card(message, services, telegram_id, request.request_id)
    else:
        await _choose_report_or_cancel(message, services, telegram_id, state, value)


async def _choose_report_or_cancel(message, services, telegram_id, state, value):
    """Advance a mission report or confirm cancellation."""
    data = deepcopy(state.payload)
    action = data["action"]
    if action == "report_result":
        await _input(
            message,
            services,
            telegram_id,
            {**data, "result": value},
            "report",
            copy_text("form_missions.choose_mission.text_17"),
            state,
        )
    elif action == "report_basis":
        if value == "url":
            await _input(
                message,
                services,
                telegram_id,
                data,
                "post_url",
                copy_text("form_effects.choose_change_basis.text_02"),
                state,
            )
        else:
            await _report_confirmation(message, services, telegram_id, data, state)
    elif action == "report_confirm":
        request = await services.missions.submit_completion(
            telegram_id=telegram_id,
            mission_id=data["mission_id"],
            character_id=data["character_id"],
            result=data["result"],
            report=data["report"],
            post_url=data.get("post_url"),
            submission_key=f"telegram:{state.draft_id}",
            recipient_user_ids=data.get("recipient_user_ids"),
        )
        await services.conversations.clear(telegram_id=telegram_id)
        await request_card(message, services, telegram_id, request.request_id)
    elif action == "cancel_confirm":
        await services.missions.cancel_mission(
            telegram_id=telegram_id,
            mission_id=data["mission_id"],
            reason=data["reason"],
            expected_revision=data["revision"],
        )
        await _finish(message, services, telegram_id, data["mission_id"])
    else:
        await _review_choice(message, services, telegram_id, state, value)


async def _finish(message, services, telegram_id, mission_id):
    """Save the completed mission form and return to the owning screen."""
    await services.conversations.clear(telegram_id=telegram_id)
    await mission_card(message, services, telegram_id, mission_id)


async def _report_confirmation(message, services, telegram_id, data, previous):
    """Show the submitted mission report before the player confirms it."""
    text = copy_text("form_missions._report_confirmation.text_01", value=RESULTS[data["result"]], report=data["report"])
    if data.get("post_url"):
        text += copy_text("form_effects._change_confirmation.text_03") + data["post_url"]
    await _choose(
        message,
        services,
        telegram_id,
        {**data, "action": "report_confirm"},
        text,
        [(copy_text("form_missions._report_confirmation.text_03"), True)],
        previous,
        title=copy_text("form_missions._report_confirmation.text_04"),
    )


async def message_mission(message, services, telegram_id, state, text):
    """Process text input for the active mission form."""
    data = deepcopy(state.payload)
    field = data["field"]
    if field == "title":
        title = mission_text(text, copy_text("presentation.render_request.text_07"), limit=256)
        await _input(
            message,
            services,
            telegram_id,
            {**data, "title": title},
            "description",
            copy_text("form_missions.message_mission.text_02"),
            state,
        )
    elif field == "description":
        await _choose(
            message,
            services,
            telegram_id,
            {**data, "description": text, "action": "create_kind"},
            copy_text("form_missions.message_mission.text_03"),
            [(label, kind) for kind, label in KINDS.items()],
            state,
        )
    elif field == "capacity":
        try:
            limit = capacity(int(text.strip()))
        except ValueError as error:
            raise ApplicationValidationError(copy_text("form_missions.message_mission.text_04")) from error
        await _choose(
            message,
            services,
            telegram_id,
            {**data, "max_participants": limit, "action": "create_confirm"},
            copy_text(
                "form_missions.message_mission.text_05",
                title=data["title"],
                mission_rank=data["mission_rank"],
                value=KINDS[data.get("mission_kind", "ordinary")],
                limit=limit,
                description=data["description"],
            ),
            [(copy_text("form_missions.message_mission.text_06"), True)],
            state,
        )
    elif field == "report":
        await _choose(
            message,
            services,
            telegram_id,
            {**data, "report": text, "action": "report_basis"},
            copy_text("form_missions.message_mission.text_07"),
            [
                (copy_text("form_effects._message_adjust_reason.text_02"), "none"),
                (copy_text("form_missions.message_mission.text_09"), "url"),
            ],
            state,
        )
    elif field == "post_url":
        await _report_confirmation(
            message, services, telegram_id, {**data, "post_url": normalize_post_url(text)}, state
        )
    elif field == "cancel_reason":
        await _choose(
            message,
            services,
            telegram_id,
            {**data, "reason": text, "action": "cancel_confirm"},
            copy_text("form_missions.message_mission.text_10") + text,
            [(copy_text("form_missions.message_mission.text_11"), True)],
            state,
        )
    elif field == "reward":
        try:
            amount = reward(int(text.strip()))
        except ValueError as error:
            raise ApplicationValidationError(copy_text("form_missions.message_mission.text_12")) from error
        await _save_participant(message, services, telegram_id, state, reward_ryo=amount)
    else:
        raise ConflictError(copy_text("form_missions.message_mission.text_13"))
