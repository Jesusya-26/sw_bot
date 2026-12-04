"""One entry point for profile corrections and reviewed dossier changes."""

from copy import deepcopy

from aiogram.types import BufferedInputFile

from sw_bot.interfaces.telegram.controls import number, send
from sw_bot.interfaces.telegram.dossier_view import DOSSIER_CATEGORIES
from sw_bot.interfaces.telegram.style import card
from sw_bot.messages import text as copy_text
from sw_bot.shared.errors.common import AccessDeniedError

from .change_input import change_category_menu, effect_menu, open_batch
from .form_common import choices, choose_state, state_set
from .form_effects import effect_question
from .form_missions import handle_mission_callback
from .form_profiles import handle_character_callback


async def change_menu(message, services, telegram_id, character_id, previous=None):
    """Accept a mixed change message immediately while retaining an unfinished proposal."""
    saved = await services.conversations.get_character_draft(
        telegram_id=telegram_id, character_id=character_id, mode="proposal"
    )
    if saved and saved.payload.get("batch_text") and saved.payload.get("_prompt", {}).get("step") == saved.step:
        await services.character_queries.get_dossier(telegram_id=telegram_id, character_id=character_id, sections=())
        state = await state_set(services, telegram_id, saved.step, saved.payload, previous)
        prompt = state.payload["_prompt"]
        await choices(
            message, state, prompt["text"], list(zip(prompt["labels"], state.payload["choices"])), title=prompt["title"]
        )
        return
    payload = proposal_payload(character_id, saved)
    if payload.get("effects"):
        await effect_menu(message, services, telegram_id, payload, previous)
    else:
        await open_batch(message, services, telegram_id, payload, previous)


def proposal_payload(character_id, saved=None):
    """Carry the draft content into another editing screen without retaining its choices."""
    keys = {"effects", "description", "basis_post_id", "basis_url", "recipient_user_ids", "recipient_labels"}
    content = {key: deepcopy(value) for key, value in saved.payload.items() if key in keys} if saved else {}
    return {"character_id": character_id, "mode": "proposal", "effects": [], "change_input": "message", **content}


async def choose_change_kind(message, services, telegram_id, state, value):
    """Route a selected category into a typed form without exposing technical effects."""
    data = deepcopy(state.payload)
    if value == "batch":
        await open_batch(message, services, telegram_id, data, state)
    elif value in {"profile", "status"}:
        await handle_character_callback(message, services, telegram_id, value, [str(data["character_id"])])
    elif value in {"development", "resources"}:
        values = (
            [(copy_text("style.text_02"), "class"), (copy_text("fields.text_03"), "element")]
            if value == "development"
            else [
                (copy_text("form_changes.choose_change_kind.text_03"), "wallet"),
                (copy_text("presentation.text_05"), "reputation"),
            ]
        )
        await choose_state(
            message,
            services,
            telegram_id,
            "change_kind",
            data,
            copy_text("form_changes.choose_change_kind.text_05"),
            [*values, (copy_text("form_changes.choose_change_kind.text_06"), "back")],
            state,
            title=copy_text("form_batch_changes._input.text_07"),
        )
    elif value == "missions":
        await handle_mission_callback(message, services, telegram_id, "missions", [str(data["character_id"])])
    elif value == "back":
        await change_category_menu(message, services, telegram_id, data, state)
    elif value == "resume":
        await effect_menu(message, services, telegram_id, data, state)
    else:
        await effect_question(
            message,
            services,
            telegram_id,
            {**data, "effect": {"kind": value, "character_id": data["character_id"]}},
            state,
        )


async def handle_change_callback(message, services, telegram_id, action, parts):
    """Route dossier-change callbacks to the active character workflow."""
    if action == "changes" and len(parts) == 1:
        await change_menu(message, services, telegram_id, number(parts[0]))
        return True
    if action == "chgedit" and len(parts) in (2, 3):
        character_id, kind = number(parts[0]), parts[1]
        category = parts[2] if len(parts) == 3 else "overview"
        if category not in DOSSIER_CATEGORIES:
            raise ValueError("invalid character category")
        await _edit_category(message, services, telegram_id, character_id, kind, category)
        return True
    return False


async def _edit_category(message, services, telegram_id, character_id, kind, category):
    """Start the chosen editor with its character and return section already selected."""
    dossier = await services.character_queries.get_dossier(
        telegram_id=telegram_id, character_id=character_id, sections=()
    )
    actor = await services.identity.get_actor(telegram_id=telegram_id)
    admin = actor.is_superadmin or dossier.village_id in actor.admin_village_ids
    if kind == "status" and not admin:
        raise AccessDeniedError(character_id, "character_edit")
    return_to = f"sw:sec:{character_id}:{category}"
    if kind in {"profile", "status"}:
        await handle_character_callback(message, services, telegram_id, kind, [str(character_id)], return_to=return_to)
        return
    effect_kind = {"combat": "technique", "social": "technique"}.get(kind, kind)
    if effect_kind not in {"inventory", "stat", "technique", "feature", "class", "element", "wallet", "reputation"}:
        raise ValueError("invalid change category")
    saved = await services.conversations.get_character_draft(
        telegram_id=telegram_id, character_id=character_id, mode="proposal"
    )
    payload = {**proposal_payload(character_id, saved), "_return_to": return_to}
    if kind in {"combat", "social"}:
        payload["_technique_scope"] = kind
    if kind == "inventory":
        payload["_inventory_context"] = True
    await effect_question(
        message, services, telegram_id, {**payload, "effect": {"kind": effect_kind, "character_id": character_id}}
    )


async def handle_export_callback(message, services, telegram_id, action, parts):
    """Choose a format and send the authorized current dossier as a persistent file."""
    if action != "export" or len(parts) not in (1, 2):
        return False
    character_id = number(parts[0])
    if len(parts) == 1:
        await services.character_queries.get_dossier(telegram_id=telegram_id, character_id=character_id, sections=())
        await send(
            message,
            card(
                copy_text("form_changes.handle_export_callback.text_01"),
                copy_text("form_changes.handle_export_callback.text_02"),
            ),
            [
                [
                    ("PDF", f"sw:export:{character_id}:pdf"),
                    ("DOCX", f"sw:export:{character_id}:docx"),
                    ("TXT", f"sw:export:{character_id}:txt"),
                ],
                [(copy_text("application._route_callback.text_08"), f"sw:char:{character_id}")],
            ],
        )
    else:
        document = await services.dossier_exports.export(
            telegram_id=telegram_id, character_id=character_id, format=parts[1]
        )
        await message.answer_document(
            BufferedInputFile(document.content, filename=document.filename),
            caption=copy_text("form_changes.handle_export_callback.text_04"),
            parse_mode=None,
        )
    return True
