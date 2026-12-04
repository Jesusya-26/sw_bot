"""Authorized reads for the ordinary reviewed inventory change journey."""

from sw_bot.application.errors import ConflictError
from sw_bot.application.operations import OperationFactory
from sw_bot.messages import text as copy_text
from sw_bot.modules.inventory.changes_state import read_state
from sw_bot.modules.workflow.access import load_character_context


class InventoryChangeService:  # pylint: disable=too-few-public-methods
    """Expose canonical instances without leaking database or transport objects."""

    def __init__(self, operations: OperationFactory):
        """Bind canonical inventory reads and moves to authenticated operations."""
        self._operations = operations

    async def get_inventory(self, *, telegram_id: int, character_id: int, include_retired: bool = False) -> dict:
        """Return current scoped items and the token checked again at approval."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            character = await load_character_context(operation.connection, operation.actor, character_id)
            if character["status"] != "active" and not include_retired:
                raise ConflictError(copy_text("characters.batch_changes.BatchChangeService.compile.text_02"))
            state = await read_state(operation.connection, character_id, include_retired=include_retired)
            return {"items": state["items"], "state_token": state["state_token"]}
