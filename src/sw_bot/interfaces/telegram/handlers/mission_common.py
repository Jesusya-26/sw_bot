"""Shared persistent choice and text prompts for mission dialogs."""

from sw_bot.interfaces.telegram.controls import send
from sw_bot.interfaces.telegram.style import card
from sw_bot.messages import text as copy_text

from .form_common import choose_state, review_input_controls, state_set

# Dialog adapters carry message, services, identity and the persistent form together.
# pylint: disable=too-many-arguments,too-many-positional-arguments


async def _choose(message, services, telegram_id, data, text, options, previous=None, title=copy_text("style.text_25")):
    """Store the next mission choice step and render its buttons."""
    return await choose_state(
        message, services, telegram_id, "mission_choice", data, text, options, previous, title=title
    )


async def _input(message, services, telegram_id, data, field, text, previous=None):
    """Store a mission input step and ask for the required text."""
    state = await state_set(services, telegram_id, "mission_input", {**data, "field": field}, previous, prompt=text)
    back = f"sw:mission:{data['mission_id']}" if data.get("mission_id") else "sw:missions:admin:0"
    await send(
        message,
        card(copy_text("style.text_25"), text),
        [[(copy_text("dossier_pages.dossier_page.text_01"), back)], *review_input_controls(state)],
    )
