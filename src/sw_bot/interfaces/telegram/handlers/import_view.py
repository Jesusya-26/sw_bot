"""Render dossier source collection and the current import preview."""

from __future__ import annotations

from typing import TYPE_CHECKING

from aiogram.types import Message

from sw_bot.interfaces.telegram.editor.callbacks import callback_data
from sw_bot.interfaces.telegram.editor.state import ImportState, load_draft, save_state
from sw_bot.interfaces.telegram.presentation import inline, render_import
from sw_bot.interfaces.telegram.style import card
from sw_bot.interfaces.telegram.text import send_text
from sw_bot.messages import text as copy_text

if TYPE_CHECKING:
    from sw_bot.bootstrap.services import ApplicationServices
    from sw_bot.modules.workflow.contracts import DraftDTO


async def show_import(message: Message, services: ApplicationServices, telegram_id: int, draft_id: int) -> None:
    """Present candidates, collection, or a validated preview of the current draft."""
    draft = await load_draft(services, telegram_id, draft_id)
    candidates = draft.payload.get("candidates", [])
    if draft.payload.get("snapshot") is None and len(candidates) > 1:
        await save_state(services, telegram_id, "import_choose", ImportState(draft_id, draft.version))
        buttons = [
            [
                (
                    str(
                        candidate.get("profile", {}).get("name")
                        or copy_text("imports.show_import.text_01", value=index + 1)
                    )[:80],
                    callback_data("ichoose", draft_id, draft.version, index),
                )
            ]
            for index, candidate in enumerate(candidates)
        ]
        buttons.append(
            [
                (
                    copy_text("form_catalog_batches.choose_batch.text_11"),
                    callback_data("icollect", draft_id, draft.version),
                )
            ]
        )
        buttons.append([(copy_text("imports.show_import.text_03"), callback_data("idiscard", draft_id, draft.version))])
        await send_text(
            message,
            card(
                copy_text("imports.show_import.text_04"),
                copy_text("imports.show_import.text_05"),
                icon=copy_text("icons.document"),
            ),
            inline(buttons),
        )
        return
    if draft.payload.get("snapshot") is None:
        await collect_sources(message, services, telegram_id, draft)
        return
    preview = await services.dossiers.preview_import(telegram_id=telegram_id, draft_id=draft_id)
    await save_state(services, telegram_id, "import_preview", ImportState(draft_id, draft.version))
    buttons = []
    if preview.can_submit:
        buttons.append([(copy_text("imports.show_import.text_06"), callback_data("isubmit", draft_id, draft.version))])
        buttons.append([(copy_text("form_common.choose_state.text_04"), f"sw:irecipients:{draft_id}:{draft.version}")])
    buttons.extend(
        [
            [(copy_text("form_review._review_controls.text_04"), f"sw:draftview:{draft_id}")],
            [
                (
                    copy_text("dialog.DossierEditor.extensions.text_09"),
                    callback_data("ifields", draft_id, draft.version, 0),
                )
            ],
            [(copy_text("form_review._review_controls.text_09"), callback_data("iext", draft_id, draft.version))],
            [
                (copy_text("form_catalog_admin.show_entries.text_04"), callback_data("iadd", draft_id, draft.version)),
                (copy_text("imports.show_import.text_12"), callback_data("iremove", draft_id, draft.version)),
            ],
            [(copy_text("imports.show_import.text_13"), callback_data("icollect", draft_id, draft.version))],
            [(copy_text("imports.show_import.text_03"), callback_data("idiscard", draft_id, draft.version))],
        ]
    )
    await send_text(message, render_import(preview.snapshot, preview.issues), inline(buttons))


async def collect_sources(message: Message, services: ApplicationServices, telegram_id: int, draft: DraftDTO) -> None:
    """Open the source collection screen for the active dossier draft."""
    await save_state(services, telegram_id, "import_collect", ImportState(draft.draft_id, draft.version))
    buttons = [
        [
            (
                copy_text("attachments.handle_attachment_callback.text_05"),
                callback_data("iparse", draft.draft_id, draft.version),
            )
        ]
    ]
    if draft.payload.get("snapshot") is not None:
        buttons.append([(copy_text("dialog.DossierEditor.extensions.text_04"), callback_data("iview", draft.draft_id))])
    buttons.append(
        [(copy_text("imports.show_import.text_03"), callback_data("idiscard", draft.draft_id, draft.version))]
    )
    await send_text(
        message,
        card(
            copy_text("application.show_start.text_13"),
            copy_text("import.upload_prompt", value=len(draft.payload.get("source_ids", []))),
            icon=copy_text("icons.document"),
        ),
        inline(buttons),
    )
