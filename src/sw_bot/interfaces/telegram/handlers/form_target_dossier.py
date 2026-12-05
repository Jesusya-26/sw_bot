"""Import desired dossier values into a moderated change proposal."""

import asyncio

from aiogram.types import BufferedInputFile

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.integrations.documents.extract import DocumentExtractionError, extract_text
from sw_bot.interfaces.telegram.controls import number
from sw_bot.messages import text as copy_text
from sw_bot.shared.errors.common import AccessDeniedError

from .change_summary_view import show_change_summary, target_admin_mode
from .form_common import choose_state
from .navigation import request_card
from .source_uploads import download_dossier_source


async def resume_target(message, services, telegram_id, action, parts):
    """Open an authorized character's target editor from its card or a decision."""
    if action != "targetresume" or len(parts) != 1:
        return False
    await target_prompt(message, services, telegram_id, {"character_id": number(parts[0])}, None)
    return True


async def target_prompt(message, services, telegram_id, payload, previous):
    """Open the target input for the owner or a currently scoped administrator."""
    character_id = payload["character_id"]
    administrative = await target_admin_mode(services, telegram_id, character_id)
    if administrative is None:
        raise AccessDeniedError(character_id, "target_dossier")
    if payload.get("mode") == "target":
        data = {**payload, "administrative": administrative}
    else:
        saved = await services.conversations.get_character_draft(
            telegram_id=telegram_id, character_id=character_id, mode="target"
        )
        if saved and saved.payload.get("target_text"):
            await show_change_summary(
                message,
                services,
                telegram_id,
                {**saved.payload, "administrative": administrative},
                previous,
                recover=True,
            )
            return
        data = {"character_id": character_id, "mode": "target", "administrative": administrative}
    values = [(copy_text("changes.target.template"), "template")]
    if data.get("target_text"):
        values.append((copy_text("changes.summary.back"), "back"))
    await choose_state(
        message,
        services,
        telegram_id,
        "target_input",
        data,
        copy_text("changes.target.prompt"),
        values,
        previous,
        title=copy_text("changes.target.title"),
    )


async def choose_target(message, services, telegram_id, state, value):
    """Send the editable current values without leaving the import input."""
    if value == "back":
        await show_change_summary(message, services, telegram_id, state.payload, state)
        return
    if value != "template":
        raise ConflictError(copy_text("application._cancel_input.text_01"))
    text = await services.dossier_changes.get_target_text(
        telegram_id=telegram_id,
        character_id=state.payload["character_id"],
        administrative=state.payload.get("administrative", False),
    )
    await message.answer_document(
        BufferedInputFile(text.encode("utf-8"), filename="dossier-target.txt"),
        caption=copy_text("changes.target.template_caption"),
        parse_mode=None,
    )


async def message_target(message, services, telegram_id, state, text):
    """Extract an upload or use the submitted text as the target source."""
    if getattr(message, "document", None) is not None:
        filename, _, content = await download_dossier_source(message)
        try:
            text = await asyncio.to_thread(extract_text, content, filename, strip_page_numbers=True)
        except DocumentExtractionError as exc:
            raise ApplicationValidationError(str(exc)) from exc
    if not isinstance(text, str) or not text.strip():
        raise ApplicationValidationError(copy_text("imports._upload_source.text_01"))
    await show_change_summary(message, services, telegram_id, {**state.payload, "target_text": text}, state)


async def submit_target(message, services, telegram_id, state):
    """Create one pending request using the same source and reviewed projection."""
    data = state.payload
    try:
        request = await services.dossier_changes.submit_target(
            telegram_id=telegram_id,
            character_id=data["character_id"],
            text=data["target_text"],
            proof=data["target_proof"],
            reason=data["description"],
            submission_key=f"telegram:{state.draft_id}",
            basis_post_id=data.get("basis_post_id"),
            basis_url=data.get("basis_url"),
            recipient_user_ids=data.get("recipient_user_ids"),
            telegram_draft=(state.draft_id, state.revision),
            administrative=data.get("administrative", False),
        )
    except ConflictError:
        await show_change_summary(message, services, telegram_id, data, state, refreshed=True)
        return
    await request_card(message, services, telegram_id, request.request_id)
