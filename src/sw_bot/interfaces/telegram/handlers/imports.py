"""Collect original dossier uploads and coordinate their confirmation dialog."""

from __future__ import annotations

from typing import TYPE_CHECKING

from aiogram.types import Message

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.interfaces.telegram.editor.callbacks import ImportCallback, callback_data
from sw_bot.interfaces.telegram.editor.dialog import DossierEditor
from sw_bot.interfaces.telegram.editor.state import ImportState, load_draft, save_state
from sw_bot.interfaces.telegram.presentation import inline
from sw_bot.interfaces.telegram.style import card
from sw_bot.interfaces.telegram.text import send_text
from sw_bot.messages import text as copy_text
from sw_bot.modules.conversations.service import Conversation
from sw_bot.modules.workflow.contracts import DraftDTO

from .import_view import collect_sources, show_import
from .registration import open_registration
from .request_recipients import open_recipient_picker
from .source_uploads import download_dossier_source

if TYPE_CHECKING:
    from sw_bot.bootstrap.services import ApplicationServices

_EDITOR_ACTIONS = frozenset(("ifields", "ifield", "iadd", "iremove", "imodtarget", "iext", "iextpage"))


async def begin_import(message: Message, services: ApplicationServices, telegram_id: int) -> None:
    """Resume the current dossier draft, or create one through the application service."""
    onboarding = await services.identity.get_onboarding_state(telegram_id=telegram_id)
    if onboarding.state in {"needs_registration", "registration_pending"}:
        await open_registration(message, services, telegram_id)
        return
    draft = await services.dossiers.start_import(telegram_id=telegram_id)
    await show_import(message, services, telegram_id, draft.draft_id)


def _editor(message: Message, services: ApplicationServices, telegram_id: int) -> DossierEditor:
    """Bind an import editor to the current actor and preview callback."""

    async def preview(draft_id: int) -> None:
        """Reopen the import preview after a successful editor save."""
        await show_import(message, services, telegram_id, draft_id)

    return DossierEditor(message, services, telegram_id, preview)


async def handle_import_callback(
    message: Message, services: ApplicationServices, telegram_id: int, action: str, parts: list[str]
) -> bool:
    """Validate callbacks once, then delegate editing or run an import transition."""
    callback = ImportCallback.parse("isubmit" if action == "irecipients" else action, parts)
    if callback is None:
        return False
    current = await services.conversations.get(telegram_id=telegram_id)
    if (
        current
        and current.step in {"notification_recipients", "notification_recipient_input"}
        and action not in {"istart", "iview"}
    ):
        raise ConflictError(copy_text("imports.handle_import_callback.text_01"))
    values = callback.values
    if action == "istart":
        await begin_import(message, services, telegram_id)
    elif action == "iview":
        await show_import(message, services, telegram_id, values[0])
    elif action == "ianswer":
        await _editor(message, services, telegram_id).answer(callback)
    else:
        draft = await load_draft(services, telegram_id, values[0], values[1])
        if action == "irecipients":
            current = await services.conversations.get(telegram_id=telegram_id)
            if current is None or current.payload.get("draft_id") != draft.draft_id:
                current = await save_state(
                    services, telegram_id, "import_preview", ImportState(draft.draft_id, draft.version)
                )
            await open_recipient_picker(message, services, telegram_id, current, imported=True)
        elif action in _EDITOR_ACTIONS:
            await _editor(message, services, telegram_id).handle(callback, draft)
        elif action == "icollect":
            await collect_sources(message, services, telegram_id, draft)
        elif action == "idiscard":
            await services.dossiers.discard_draft(
                telegram_id=telegram_id, draft_id=draft.draft_id, expected_revision=draft.version
            )
            await services.conversations.clear(telegram_id=telegram_id)
            await send_text(
                message,
                card(
                    copy_text("imports.handle_import_callback.text_02"),
                    copy_text("imports.handle_import_callback.text_03"),
                ),
            )
        elif action == "iparse":
            changed = await services.dossiers.parse_source(
                telegram_id=telegram_id, draft_id=draft.draft_id, expected_revision=draft.version
            )
            await show_import(message, services, telegram_id, changed.draft_id)
        elif action == "ichoose":
            changed = await services.dossiers.select_candidate(
                telegram_id=telegram_id,
                draft_id=draft.draft_id,
                candidate_index=values[2],
                expected_revision=draft.version,
            )
            await show_import(message, services, telegram_id, changed.draft_id)
        elif action == "isubmit":
            current = await services.conversations.get(telegram_id=telegram_id)
            recipients = (
                current.payload.get("recipient_user_ids")
                if current and current.payload.get("draft_id") == draft.draft_id
                else None
            )
            request = await services.dossiers.submit_import(
                telegram_id=telegram_id,
                draft_id=draft.draft_id,
                submission_key=f"import:{draft.draft_id}",
                expected_revision=draft.version,
                recipient_user_ids=recipients,
            )
            await services.conversations.clear(telegram_id=telegram_id)
            await send_text(
                message,
                card(
                    copy_text("imports.handle_import_callback.text_04"),
                    copy_text("imports.handle_import_callback.text_05", request_id=request.request_id),
                    icon=copy_text("icons.success"),
                ),
                inline(
                    [
                        [
                            (
                                copy_text("notifications.make_sender.sender.text_02"),
                                callback_data("req", request.request_id),
                            )
                        ]
                    ]
                ),
            )
    return True


async def _upload_source(
    message: Message, services: ApplicationServices, telegram_id: int, draft: DraftDTO
) -> DraftDTO:
    """Validate and download a dossier source document before adding it to the draft."""
    document = message.document
    if document is None:
        if not (message.text or "").strip():
            raise ApplicationValidationError(copy_text("imports._upload_source.text_01"))
        # Parsing may trim its own input; the archived source retains the submitted whitespace.
        return await services.dossiers.add_source(
            telegram_id=telegram_id, draft_id=draft.draft_id, text=message.text, expected_revision=draft.version
        )
    filename, extension, content = await download_dossier_source(message)
    return await services.dossiers.add_source(
        telegram_id=telegram_id,
        draft_id=draft.draft_id,
        source_kind=extension[1:],
        content=content,
        file_name=filename,
        expected_revision=draft.version,
    )


async def handle_import_message(
    message: Message, services: ApplicationServices, telegram_id: int, conversation: Conversation | None
) -> bool:
    """Accept an upload or editor answer only for an active import form."""
    if conversation is None or conversation.step not in ("import_collect", "import_edit", "import_add"):
        return False
    text = (message.text or "").strip()
    if conversation.step in ("import_edit", "import_add"):
        if not text:
            raise ApplicationValidationError(copy_text("imports.handle_import_message.text_01"))
        await _editor(message, services, telegram_id).accept_text(conversation, text)
        return True
    state = ImportState.from_payload(conversation.payload)
    draft = await load_draft(services, telegram_id, state.draft_id, state.version)
    if text.casefold() == "готово":
        changed = await services.dossiers.parse_source(
            telegram_id=telegram_id, draft_id=draft.draft_id, expected_revision=draft.version
        )
        await show_import(message, services, telegram_id, changed.draft_id)
        return True
    changed = await _upload_source(message, services, telegram_id, draft)
    await save_state(
        services, telegram_id, "import_collect", ImportState(changed.draft_id, changed.version), conversation
    )
    await send_text(
        message,
        card(
            copy_text("imports.handle_import_message.text_02"),
            copy_text("imports.handle_import_message.text_03", value=len(changed.payload["source_ids"])),
            icon=copy_text("icons.document"),
        ),
        inline(
            [
                [
                    (
                        copy_text("attachments.handle_attachment_callback.text_05"),
                        callback_data("iparse", changed.draft_id, changed.version),
                    )
                ],
                [
                    (
                        copy_text("imports.show_import.text_03"),
                        callback_data("idiscard", changed.draft_id, changed.version),
                    )
                ],
            ]
        ),
    )
    return True
