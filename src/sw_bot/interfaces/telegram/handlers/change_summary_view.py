"""Render the reviewed projection of effect and target-dossier proposals."""

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.interfaces.telegram.controls import number
from sw_bot.messages import text as copy_text
from sw_bot.modules.workflow.contracts import post_links
from sw_bot.modules.workflow.dossier_changes import proposal_proof
from sw_bot.shared.errors.common import AccessDeniedError

from .form_common import choose_state, describe_effect_changes


async def target_admin_mode(services, telegram_id, character_id, *, dossier=None) -> bool | None:
    """Resolve owner or staff access, or return None for an unavailable editor."""
    current = await services.character_queries.get_current(telegram_id=telegram_id)
    if current is not None and current.character_id == character_id:
        return False
    actor = await services.identity.get_actor(telegram_id=telegram_id)
    if not (actor.is_superadmin or actor.admin_village_ids):
        return None
    if dossier is None:
        dossier = await services.character_queries.get_dossier(
            telegram_id=telegram_id, character_id=character_id, sections=()
        )
    if dossier.status == "active" and (actor.is_superadmin or dossier.village_id in actor.admin_village_ids):
        return True
    return None


async def show_change_summary(message, services, telegram_id, payload, previous, *, refreshed=False, recover=False):
    """Show the full current projection before accepting a reason or submission."""
    data = {**payload, "summary": True}
    character = await services.character_queries.get_dossier(
        telegram_id=telegram_id, character_id=data["character_id"], sections=()
    )
    problem = None
    try:
        changes, data = await _projection(services, telegram_id, data)
    except (ApplicationValidationError, ConflictError) as exc:
        if not (refreshed or recover or data.get("summary_error")):
            raise
        changes, problem = (), exc.public_message
        data["summary_error"] = problem
    else:
        data.pop("summary_error", None)

    body = ([copy_text("changes.summary.refreshed")] if refreshed else []) + [
        copy_text("changes.summary.character", name=character.name),
    ]
    if problem:
        body.append(problem)
    elif changes:
        body.append(await describe_effect_changes(services, telegram_id, changes))
    else:
        body.append(copy_text("changes.target.same"))
    values = []
    reason = data.get("description")
    if changes:
        if reason:
            body.append(copy_text("changes.summary.reason", reason=reason))
            values.append((copy_text("form_effects._change_confirmation.text_04"), True))
            values.append((copy_text("changes.summary.edit_reason"), "reason"))
        else:
            body.append(copy_text("changes.summary.reason_prompt"))
    if data.get("mode") == "target":
        values.append((copy_text("changes.target.replace"), "target"))
    else:
        values.append((copy_text("changes.summary.more"), "more"))
        if data.get("mode") == "proposal":
            values.append((copy_text("form_batch_changes._input.text_04"), "forms"))
            if await target_admin_mode(services, telegram_id, data["character_id"], dossier=character) is not None:
                values.append((copy_text("changes.target.title"), "target"))
        if data.get("effects"):
            values.append((copy_text("changes.summary.remove"), {"remove_page": 0}))

    post = "\n".join(post_links(data)) if data.get("mode") == "post" else data.get("basis_url")
    if post:
        body.append(copy_text("changes.summary.post", url=post))
    if data.get("mode") != "post" and changes:
        values.append((copy_text("changes.summary.attach"), "basis"))
        if post:
            values.append((copy_text("changes.summary.detach"), "detach"))

    step = "change_summary_readonly" if not changes else ("adjust_confirm" if reason else "adjust_reason")
    await choose_state(
        message,
        services,
        telegram_id,
        step,
        data,
        "\n\n".join(body),
        values,
        previous,
        title=copy_text("changes.summary.title"),
    )


async def _projection(services, telegram_id, data):
    """Project the current draft through its own submission workflow."""
    if data.get("mode") == "target":
        return await target_projection(services, telegram_id, data)
    changes = await services.dossier_changes.preview_changes(
        telegram_id=telegram_id, character_id=data["character_id"], effects=data["effects"]
    )
    return changes, {**data, "projection": proposal_proof(changes)}


async def target_projection(services, telegram_id, data):
    """Return the checked target changes and save only the proof for confirmation."""
    preview = await services.dossier_changes.preview_target(
        telegram_id=telegram_id,
        character_id=data["character_id"],
        text=data["target_text"],
        administrative=data.get("administrative", False),
    )
    return preview["changes"], {**data, "target_proof": preview["proof"]}


async def summary_back(message, services, telegram_id, parts):
    """Restore the current summary from an optional free-text input."""
    state = await services.conversations.get(telegram_id=telegram_id)
    if (
        not state
        or not state.payload.get("summary")
        or state.draft_id != number(parts[0])
        or state.revision != number(parts[1])
    ):
        raise ConflictError(copy_text("application._cancel_input.text_01"))
    await show_change_summary(message, services, telegram_id, state.payload, state)


async def retry_change(message, services, telegram_id, action, parts):
    """Open a new draft from an owned rejected proposal after checking current data."""
    if action != "retrychange" or len(parts) != 1:
        return False
    request_id = number(parts[0])
    request = await services.requests.get_request(telegram_id=telegram_id, request_id=request_id)
    actor = await services.identity.get_actor(telegram_id=telegram_id)
    if (
        request.submitter_user_id != actor.user_id
        or request.status != "rejected"
        or request.request_type != "manual_adjustment"
        or request.payload.get("proposal_kind") != "dossier_change"
        or request.payload.get("target_dossier")
        or not request.subject_character_id
        or not request.payload.get("effects")
    ):
        raise AccessDeniedError(request_id, "request")
    existing = await services.conversations.get_character_draft(
        telegram_id=telegram_id, character_id=request.subject_character_id, mode="proposal"
    )
    if existing:
        raise ConflictError(copy_text("changes.summary.retry_existing"))
    effects = [dict(effect) for effect in request.payload["effects"]]
    concrete_items = [effect for effect in effects if effect["kind"] == "inventory" and effect["action"] != "add"]
    if concrete_items:
        inventory = await services.inventory_changes.get_inventory(
            telegram_id=telegram_id, character_id=request.subject_character_id
        )
        for effect in concrete_items:
            effect["expected_state"] = inventory["state_token"]
    await show_change_summary(
        message,
        services,
        telegram_id,
        {
            "character_id": request.subject_character_id,
            "mode": "proposal",
            "change_input": "message",
            "effects": effects,
            "description": request.description,
            "basis_post_id": request.payload.get("basis_post_id"),
            "basis_url": request.payload.get("basis_url"),
        },
        None,
    )
    return True
