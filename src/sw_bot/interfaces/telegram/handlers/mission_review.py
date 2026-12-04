"""Review explicit participant results and manual mission rewards."""

from copy import deepcopy

from sw_bot.application.errors import ConflictError
from sw_bot.interfaces.telegram.controls import send
from sw_bot.interfaces.telegram.presentation import request_attribution
from sw_bot.interfaces.telegram.style import card
from sw_bot.messages import text as copy_text
from sw_bot.modules.missions.contracts import RESULTS

from .form_common import finish_review_input
from .mission_common import _choose, _input


async def mission_review_card(message, services, telegram_id, request_id):
    """Show the administrator the report and its participant outcomes."""
    review = await services.moderation.get_review_card(telegram_id=telegram_id, request_id=request_id)
    value = review.snapshot
    mission = await services.missions.get_mission(telegram_id=telegram_id, mission_id=value["mission_id"])
    operation = (
        copy_text("notifications.make_sender.sender.text_07")
        if value["operation"] == "join"
        else copy_text("mission_review.mission_review_card.text_02")
    )
    text = f"{request_attribution(review.request)}\n\n{mission.data['title']} [{mission.data['mission_rank']}]"
    if value.get("report"):
        text += copy_text("mission_review.mission_review_card.text_03") + value["report"]
    if value.get("external_url"):
        text += copy_text("form_effects._change_confirmation.text_03") + value["external_url"]
    text += copy_text("mission_review.mission_review_card.text_05") + RESULTS[value["result"]]
    if review.issues:
        text += copy_text("mission_review.mission_review_card.text_06") + "\n".join(
            "• " + issue for issue in review.issues
        )
    if value["operation"] == "join":
        participant = await services.character_queries.get_dossier(
            telegram_id=telegram_id, character_id=value["participants"][0]["character_id"], sections=()
        )
        text += copy_text(
            "mission_review.mission_review_card.text_07",
            name=participant.name,
            value=len(mission.participants),
            max_participants=mission.data["max_participants"],
        )
    else:
        names = {part["character_id"]: part["name"] for part in mission.participants}
        text += copy_text("mission_review.mission_review_card.text_08", total_reward_ryo=value["total_reward_ryo"])
        text += "\n".join(
            copy_text(
                "mission_review.mission_review_card.text_09",
                value=names.get(part["character_id"], "Участник"),
                value_2=RESULTS[part["result"]],
                reward_ryo=part["reward_ryo"],
            )
            for part in value["participants"][:5]
        )
        if len(value["participants"]) > 5:
            text += copy_text("mission_review.mission_review_card.text_10")
    rows = []
    if review.request.status == "pending":
        if value["operation"] == "complete":
            rows.append([(copy_text("mission_review.mission_review_card.text_11"), f"sw:mresults:{request_id}:0")])
        if review.can_approve:
            rows.append(
                [(copy_text("form_review._review_controls.text_10"), f"sw:approve:{request_id}:{review.version}")]
            )
        rows.append([(copy_text("form_review._review_controls.text_01"), f"sw:reject:{request_id}:{review.version}")])
    else:
        status_names = {
            "approved": copy_text("mission_review.mission_review_card.text_14"),
            "rejected": copy_text("presentation.text_12"),
            "cancelled": copy_text("presentation.text_13"),
        }
        text += copy_text("mission_review.mission_review_card.text_17") + status_names.get(
            review.request.status, copy_text("presentation.text_10")
        )
    rows.extend(
        [
            [(copy_text("attachments._back.text_02"), f"sw:mission:{mission.mission_id}")],
            [(copy_text("form_review._review_controls.text_14"), "sw:qback")],
        ]
    )
    await send(
        message,
        card(copy_text("mission_review.mission_review_card.text_21", operation=operation, request_id=request_id), text),
        rows,
    )


async def mission_results(message, services, telegram_id, request_id, page=0):
    """List the participant results available for mission review."""
    review = await services.moderation.get_review_card(telegram_id=telegram_id, request_id=request_id)
    mission = await services.missions.get_mission(telegram_id=telegram_id, mission_id=review.snapshot["mission_id"])
    names = {part["character_id"]: part["name"] for part in mission.participants}
    options = []
    for index, part in enumerate(review.snapshot["participants"]):
        if page * 10 <= index < (page + 1) * 10:
            options.append(
                (
                    copy_text(
                        "mission_review.mission_results.text_01",
                        value=names.get(part["character_id"], "Участник"),
                        value_2=RESULTS[part["result"]],
                        reward_ryo=part["reward_ryo"],
                    ),
                    {"index": index},
                )
            )
    if len(review.snapshot["participants"]) > (page + 1) * 10:
        options.append((copy_text("dossier_pages.dossier_page.text_02"), {"page": page + 1}))
    if page:
        options.append((copy_text("dossier_pages.dossier_page.text_01"), {"page": page - 1}))
    await _choose(
        message,
        services,
        telegram_id,
        {"action": "review_participant", "request_id": request_id, "version": review.version},
        copy_text("mission_review.mission_results.text_04"),
        options,
        title=copy_text("mission_review.mission_results.text_05"),
    )


async def _review_choice(message, services, telegram_id, state, value):
    """Dispatch a persisted answer in the mission review form."""
    data = deepcopy(state.payload)
    if data["action"] == "review_participant":
        if "page" in value:
            await mission_results(message, services, telegram_id, data["request_id"], value["page"])
        else:
            await _choose(
                message,
                services,
                telegram_id,
                {**data, "action": "review_field", "index": value["index"]},
                copy_text("mission_review._review_choice.text_01"),
                [
                    (copy_text("mission_review._review_choice.text_02"), "result"),
                    (copy_text("mission_review._review_choice.text_03"), "reward"),
                ],
                state,
            )
    elif data["action"] == "review_field":
        if value == "result":
            await _choose(
                message,
                services,
                telegram_id,
                {**data, "action": "review_result"},
                copy_text("mission_review._review_choice.text_04"),
                [(RESULTS[key], key) for key in ("success", "failure")],
                state,
            )
        else:
            await _input(
                message,
                services,
                telegram_id,
                data,
                "reward",
                copy_text("mission_review._review_choice.text_05"),
                state,
            )
    elif data["action"] == "review_result":
        await _save_participant(message, services, telegram_id, state, result=value)
    else:
        raise ConflictError(copy_text("mission_review._review_choice.text_06"))


async def _save_participant(message, services, telegram_id, state, **updates):
    """Validate and save one reviewed participant result."""
    data = state.payload
    review = await services.moderation.get_review_card(telegram_id=telegram_id, request_id=data["request_id"])
    if review.version != data["version"]:
        raise ConflictError(copy_text("mission_review._save_participant.text_01"))
    snapshot = deepcopy(review.snapshot)
    snapshot["participants"][data["index"]].update(updates)
    outcomes = {part["result"] for part in snapshot["participants"]}
    if "unknown" not in outcomes:
        snapshot["result"] = next(iter(outcomes)) if len(outcomes) == 1 else "mixed"
    await services.moderation.save_review_draft(
        telegram_id=telegram_id, request_id=data["request_id"], snapshot=snapshot, expected_version=review.version
    )
    await finish_review_input(services, telegram_id)
    await mission_results(message, services, telegram_id, data["request_id"])
