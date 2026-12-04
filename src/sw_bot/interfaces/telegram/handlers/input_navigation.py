"""Describe and resume real inputs without treating saved browser state as a form."""

from sw_bot.application.policies import require_village_admin
from sw_bot.interfaces.telegram.controls import send
from sw_bot.interfaces.telegram.presentation import PROFILE_LABELS
from sw_bot.interfaces.telegram.style import card
from sw_bot.interfaces.telegram.text import in_workspace
from sw_bot.messages import catalog
from sw_bot.messages import text as copy_text
from sw_bot.modules.dossiers.editing import LABELS, STAT_LABELS
from sw_bot.shared.errors.common import AccessDeniedError

from .form_common import choices, review_input_controls
from .form_review import review_card
from .forms import MESSAGE_HANDLERS


def accepts_input(state):
    """Use the same registry as message dispatch; menus and filters are not inputs."""
    return state is not None and state.step in {
        *MESSAGE_HANDLERS,
        "attachment_upload",
        "import_collect",
        "import_edit",
        "pass_membership_input",
        "pass_publication_input",
        "pass_appearance_input",
    }


def input_context(state):
    """Name the task and field using public labels, never internal step identifiers."""
    step, data = state.step, state.payload
    context = _input_task(step, data)
    field = data.get("field", "").split(".")[-1]
    label = {**LABELS, **PROFILE_LABELS}.get(field) or catalog().get(f"vexport.field.{field}")
    prefix = data.get("stat_prefix", "").split(".")
    if len(prefix) == 2 and prefix[0] == "stats" and prefix[1].isdigit():
        rows = data.get("snapshot", {}).get("stats", [])
        if int(prefix[1]) < len(rows):
            row = rows[int(prefix[1])]
            label = row.get("name") or STAT_LABELS.get(row.get("code")) or label
    prompt_title = data.get("_prompt", {}).get("title")
    if prompt_title and prompt_title not in {context, copy_text("form_common.choices.text_01")}:
        label = prompt_title
    return f"{context} · {label}" if label else context


def _input_task(step, data):
    """Select the workflow label for a saved form."""
    if step.startswith("pass_"):
        context = "SHINOBIPASS"
    elif data.get("request_id") is not None:
        context = copy_text("input.review", request_id=data["request_id"])
    elif step.startswith("registration"):
        context = copy_text("registration.open_registration.text_14")
    elif step.startswith("mission"):
        context = copy_text("input.mission")
    elif step.startswith("attachment"):
        context = copy_text("attachments.handle_attachment_callback.text_01")
    elif data.get("catalog_admin") or step.startswith("catalog"):
        context = copy_text("review_checks._category.text_01")
    elif step.startswith("village_manage"):
        context = copy_text("input.village")
    elif step.startswith("import"):
        context = copy_text("application.show_start.text_13")
    elif step == "post_url":
        context = copy_text("input.post")
    elif data.get("character_id"):
        context = copy_text("input.dossier")
    else:
        context = copy_text("input.search") if "search" in step else copy_text("input.form")
    return context


async def _authorize(services, telegram_id, state):
    """Recheck permissions before showing a saved prompt that may contain private values."""
    data = state.payload
    actor = await services.identity.get_actor(telegram_id=telegram_id)
    if state.step == "pass_appearance_input":
        await services.shinobipass.appearance.get(
            telegram_id=telegram_id, character_id=data["character_id"], for_edit=True
        )
    elif state.step.startswith("pass_"):
        if not actor.is_superadmin:
            raise AccessDeniedError(actor.user_id, "shinobipass")
    elif data.get("request_id") is not None:
        await services.moderation.get_review_card(telegram_id=telegram_id, request_id=data["request_id"])
    elif data.get("catalog_admin") or state.step.startswith("catalog_admin") or data.get("user_id") is not None:
        if not actor.is_superadmin:
            raise AccessDeniedError(actor.user_id, "input")
    elif data.get("character_id") is not None:
        dossier = await services.character_queries.get_dossier(
            telegram_id=telegram_id, character_id=data["character_id"], sections=()
        )
        return dossier.name
    elif data.get("mission_id") is not None:
        mission = await services.missions.get_mission(telegram_id=telegram_id, mission_id=data["mission_id"])
        if data.get("field") not in {"report", "post_url"} and not mission.can_manage:
            raise AccessDeniedError(data["mission_id"], "mission")
        return mission.data["title"]
    elif data.get("village_id") is not None:
        if not state.step.startswith("registration"):
            require_village_admin(actor, data["village_id"])
            village = await services.villages.get_admin_details(telegram_id=telegram_id, village_id=data["village_id"])
            return village.name
    elif state.step.startswith("attachment"):
        await services.attachments.list_for_target(
            telegram_id=telegram_id, target_kind=data["target_kind"], target_id=data["target_id"]
        )


async def describe_input(services, telegram_id, state):
    """Resolve the current subject name using the same access checks as the form."""
    subject = await _authorize(services, telegram_id, state)
    context = input_context(state)
    return f"{context} · {subject}" if subject and subject not in context else context


async def resume_input(message, services, telegram_id, state):
    """Repeat a stored choice prompt or explain which value the current input expects."""
    context = await describe_input(services, telegram_id, state)
    if in_workspace() and state.step == "reject_reason":
        await review_card(message, services, telegram_id, state.payload["request_id"], rejection_state=state)
        return
    prompt = state.payload.get("_prompt", {})
    if prompt.get("step") == state.step:
        values = list(zip(prompt["labels"], state.payload.get("choices", [])))
        await choices(message, state, prompt["text"], values, title=context)
    else:
        hint = copy_text("input.value_hint")
        if "search" in state.step:
            hint = copy_text("input.search_hint")
        elif state.step == "post_url" or state.payload.get("field") in {"post_url", "questionnaire_url"}:
            hint = copy_text("input.link_hint")
        elif state.step == "review_stat":
            hint = copy_text("input.stat_hint")
        elif state.step == "import_collect":
            hint = copy_text("input.import_hint")
        await send(message, card(context, hint), review_input_controls(state))
