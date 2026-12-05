"""Persistent Telegram form entry points and step dispatch tables."""

from __future__ import annotations

from copy import deepcopy
from typing import TYPE_CHECKING, Any

from aiogram.types import Message

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.interfaces.telegram.controls import number
from sw_bot.interfaces.telegram.controls import send as say
from sw_bot.interfaces.telegram.style import card
from sw_bot.messages import text as copy_text
from sw_bot.modules.conversations.service import Conversation

from .attachments import ATTACHMENT_ACTIONS, choose_attachment, handle_attachment_callback, handle_attachment_message
from .change_summary_view import retry_change
from .form_administration import (
    _choice_user_action,
    _choice_user_confirm,
    _choice_user_village,
    _choice_village_view,
    _message_character_search,
    handle_administration_callback,
)
from .form_batch_changes import choose_batch, message_batch
from .form_catalog_admin import (
    choose_catalog_admin,
    handle_catalog_admin_callback,
    message_catalog_search,
    message_catalog_value,
)
from .form_catalog_batches import message_catalog_batch, message_catalog_batch_raw
from .form_change_summary import choose_change_summary
from .form_changes import choose_change_kind, handle_change_callback, handle_export_callback
from .form_common import _message_lookup_search, state_set
from .form_effects import (
    _choice_adjust_confirm,
    _choice_effect_kind,
    _choice_effect_value,
    _message_adjust_reason,
    _message_effect_text,
    choose_change_basis,
    handle_effect_callback,
    message_change_basis_url,
)
from .form_inventory import choose_inventory, message_inventory
from .form_missions import MISSION_ACTIONS, choose_mission, handle_mission_callback, message_mission
from .form_posts import handle_post_callback
from .form_profiles import (
    _choice_post_confirm,
    _choice_post_type,
    _choice_profile_catalog,
    _choice_profile_confirm,
    _choice_profile_field,
    _message_post_url,
    _message_profile_text,
    handle_character_callback,
)
from .form_review import (
    _choice_review_collection,
    _choice_review_entry,
    _choice_review_extension,
    _choice_review_extension_item,
    _choice_review_field,
    _choice_review_field_value,
    _choice_review_parent,
    _message_reject_reason,
    _message_review_add_name,
    _message_review_stat,
    _message_review_text,
    handle_review_callback,
)
from .form_target_dossier import choose_target, message_target, resume_target
from .queue_filters import QUEUE_ACTIONS, handle_queue_callback
from .registration import choose_registration, handle_registration_callback, message_registration
from .request_recipients import choose_recipients, message_recipient_names, open_recipient_picker, return_to_recipients
from .review_batches import batch_value, choose_batch_preview, choose_batch_selection
from .review_catalogs import (
    _choice_reference,
    _choice_reference_confirm,
    _choice_reference_match,
    _choice_reference_metadata,
    _message_reference_projectile_factor,
    _message_reference_search,
)
from .review_editing import _message_sealing_operation, choose_editor, choose_item_resolution
from .review_new_item import choose_new_item, message_item_modifications, message_new_item
from .review_new_technique import choose_new_technique, message_new_technique
from .village_management import (
    MANAGEMENT_ACTIONS,
    choose_village_management,
    handle_village_management_callback,
    message_village_management,
)
from .village_views import VILLAGE_ACTIONS, handle_village_callback

if TYPE_CHECKING:
    from sw_bot.bootstrap.services import ApplicationServices

CALLBACK_HANDLERS = {
    "register": handle_registration_callback,
    **dict.fromkeys(ATTACHMENT_ACTIONS, handle_attachment_callback),
    **dict.fromkeys(MANAGEMENT_ACTIONS, handle_village_management_callback),
    **dict.fromkeys(QUEUE_ACTIONS, handle_queue_callback),
    **dict.fromkeys(VILLAGE_ACTIONS, handle_village_callback),
    **dict.fromkeys(MISSION_ACTIONS, handle_mission_callback),
    "post": handle_post_callback,
    "postchange": handle_post_callback,
    "changes": handle_change_callback,
    "chgedit": handle_change_callback,
    "changesummary": handle_effect_callback,
    "retrychange": retry_change,
    "targetresume": resume_target,
    "export": handle_export_callback,
    "catalog": handle_catalog_admin_callback,
    "profile": handle_character_callback,
    "status": handle_character_callback,
    "adjust": handle_character_callback,
    "postnew": handle_character_callback,
    "review": handle_review_callback,
    "rclan": handle_review_callback,
    "rchecks": handle_review_callback,
    "rbgroup": handle_review_callback,
    "rbstart": handle_review_callback,
    "rstatcode": handle_review_callback,
    "rfix": handle_review_callback,
    "approve": handle_review_callback,
    "reject": handle_review_callback,
    "redit": handle_review_callback,
    "refs": handle_review_callback,
    "rlist": handle_review_callback,
    "rext": handle_review_callback,
    "reffects": handle_effect_callback,
    "searchchars": handle_administration_callback,
    "users": handle_administration_callback,
    "villages": handle_administration_callback,
    "user": handle_administration_callback,
}


async def handle_form_callback(
    message: Message, services: ApplicationServices, telegram_id: int, action: str, parts: list[str]
) -> bool:
    """Dispatch current form buttons and reject a stale persisted revision."""
    if action == "f":
        if len(parts) != 3:
            return False
        state = await services.conversations.get(telegram_id=telegram_id)
        if state is None or state.draft_id != number(parts[0]) or state.revision != number(parts[1]):
            raise ConflictError(copy_text("application._cancel_input.text_01"))
        index = int(parts[2])
        if index < 0 or index >= len(state.payload.get("choices", [])):
            raise ValueError("invalid choice")
        await form_choice(message, services, telegram_id, state, state.payload["choices"][index])
        return True
    handler = CALLBACK_HANDLERS.get(action)
    if handler is None:
        return False
    return await handler(message, services, telegram_id, action, parts)


CHOICE_HANDLERS = {
    "registration_choice": choose_registration,
    "registration_input": choose_registration,
    "registration_confirm": choose_registration,
    "batch_category": choose_batch,
    "batch_text": choose_batch,
    "batch_preview": choose_batch,
    "attachment_upload": choose_attachment,
    "attachment_choice": choose_attachment,
    "village_manage": choose_village_management,
    "village_manage_input": choose_village_management,
    "notification_recipients": choose_recipients,
    "notification_recipient_input": return_to_recipients,
    "inventory_choice": choose_inventory,
    "mission_choice": choose_mission,
    "change_kind": choose_change_kind,
    "change_basis": choose_change_basis,
    "change_remove": choose_change_summary,
    "target_input": choose_target,
    "change_summary_readonly": choose_change_summary,
    "catalog_admin": choose_catalog_admin,
    "catalog_admin_value": choose_catalog_admin,
    "catalog_admin_batch_source": choose_catalog_admin,
    "catalog_admin_batch_raw": choose_catalog_admin,
    "post_type": _choice_post_type,
    "post_confirm": _choice_post_confirm,
    "profile_field": _choice_profile_field,
    "profile_catalog": _choice_profile_catalog,
    "profile_confirm": _choice_profile_confirm,
    "review_field": _choice_review_field,
    "review_editor": choose_editor,
    "review_item_resolution": choose_item_resolution,
    "review_batch_select": choose_batch_selection,
    "review_batch_value": batch_value,
    "review_batch_preview": choose_batch_preview,
    "review_field_value": _choice_review_field_value,
    "review_collection": _choice_review_collection,
    "review_parent": _choice_review_parent,
    "review_entry": _choice_review_entry,
    "review_extension_item": _choice_review_extension_item,
    "review_extension": _choice_review_extension,
    "reference": _choice_reference,
    "reference_match": _choice_reference_match,
    "reference_confirm": _choice_reference_confirm,
    "reference_metadata": _choice_reference_metadata,
    "reference_item_improvements": choose_new_item,
    "review_new_technique": choose_new_technique,
    "review_new_technique_field": choose_new_technique,
    "effect_kind": _choice_effect_kind,
    "effect_value": _choice_effect_value,
    "adjust_confirm": _choice_adjust_confirm,
    "adjust_reason": choose_change_summary,
    "user_action": _choice_user_action,
    "village_view": _choice_village_view,
    "user_village": _choice_user_village,
    "user_confirm": _choice_user_confirm,
}


async def form_choice(
    message: Message, services: ApplicationServices, telegram_id: int, state: Conversation, value: Any
) -> None:
    """Continue a typed choice or open its catalog search dialog."""
    data = deepcopy(state.payload)
    step = state.step
    if isinstance(value, dict) and value.get("notification_recipients") is True:
        if step not in {"post_confirm", "profile_confirm", "adjust_confirm", "mission_choice"}:
            raise ConflictError(copy_text("forms.form_choice.text_01"))
        await open_recipient_picker(message, services, telegram_id, state)
        return
    if (
        isinstance(value, dict)
        and value.get("search")
        and (step in {"effect_value", "profile_catalog", "user_village", "village_view"})
    ):
        await state_set(services, telegram_id, "lookup_search", {**data, "lookup": value}, state)
        await say(message, card(copy_text("forms.form_choice.text_02"), copy_text("forms.form_choice.text_03")))
        return
    handler = CHOICE_HANDLERS.get(step)
    if handler is None:
        raise ConflictError(copy_text("forms.form_choice.text_04"))
    await handler(message, services, telegram_id, state, value)


MESSAGE_HANDLERS = {
    "registration_input": message_registration,
    "batch_text": message_batch,
    "village_manage_input": message_village_management,
    "notification_recipient_input": message_recipient_names,
    "inventory_text": message_inventory,
    "mission_input": message_mission,
    "change_basis_url": message_change_basis_url,
    "catalog_admin_search": message_catalog_search,
    "catalog_admin_value": message_catalog_value,
    "catalog_admin_batch_source": message_catalog_batch,
    "catalog_admin_batch_raw": message_catalog_batch_raw,
    "post_url": _message_post_url,
    "profile_text": _message_profile_text,
    "review_text": _message_review_text,
    "review_sealing_operation": _message_sealing_operation,
    "review_stat": _message_review_stat,
    "review_batch_text": batch_value,
    "review_field_value": _message_review_text,
    "reference_search": _message_reference_search,
    "reference_projectile_factor": _message_reference_projectile_factor,
    "reference_item_definition": message_new_item,
    "review_new_technique_field": message_new_technique,
    "reference_item_modifications": message_item_modifications,
    "review_add_name": _message_review_add_name,
    "lookup_search": _message_lookup_search,
    "effect_text": _message_effect_text,
    "adjust_reason": _message_adjust_reason,
    "target_input": message_target,
    "reject_reason": _message_reject_reason,
    "character_search": _message_character_search,
}


async def handle_form_message(
    message: Message, services: ApplicationServices, telegram_id: int, state: Conversation
) -> bool:
    """Consume text or uploaded files only for a registered persistent form step."""
    if state.step == "attachment_upload":
        return await handle_attachment_message(message, services, telegram_id, state)
    text = message.text
    if state.step == "target_input" and getattr(message, "document", None) is not None:
        await message_target(message, services, telegram_id, state, text)
        return True
    handler = MESSAGE_HANDLERS.get(state.step)
    if handler is None:
        return False
    if not text or len(text) > 16000:
        raise ApplicationValidationError(copy_text("forms.handle_form_message.text_01"))
    await handler(message, services, telegram_id, state, text)
    return True


__all__ = ["handle_form_callback", "handle_form_message"]
