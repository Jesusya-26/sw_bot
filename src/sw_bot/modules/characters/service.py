"""Read or select the caller's active character in one application operation."""

from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from sw_bot.application.errors import CharacterNotFoundError, CharacterUnavailableError
from sw_bot.application.operations import OperationFactory
from sw_bot.application.policies import require_owner
from sw_bot.database.repositories.characters import CharacterRepository
from sw_bot.modules.characters.contracts import CharacterSummary


def _summary(row: Mapping[str, Any]) -> CharacterSummary:
    """Project the stable identity fields returned by selection operations."""
    return CharacterSummary(
        character_id=row["character_id"],
        name=row["name"],
        village_id=row["village_id"],
        rank_id=row["rank_id"],
        clan_id=row["clan_id"],
        status=row["status"],
        is_active=row["is_active"],
    )


class CharacterService:
    """Read or select the character currently associated with a player."""

    def __init__(self, operations: OperationFactory):
        """Bind character selection to actor-scoped database operations."""
        self._operations = operations

    async def get_active(self, *, telegram_id: int) -> CharacterSummary | None:
        """Return the active character selected for the authenticated player."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            row = await CharacterRepository(operation.connection).get_active(operation.actor.user_id)
            return _summary(row) if row is not None else None

    async def select_active(self, *, telegram_id: int, character_id: int) -> CharacterSummary:
        """Select one owned character after validating its eligibility."""
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            repository = CharacterRepository(operation.connection)
            row = await repository.get_for_update(character_id)
            if row is None:
                raise CharacterNotFoundError(character_id)
            require_owner(operation.actor, row["user_id"], entity="character", entity_id=character_id)
            if row["status"] != "active":
                raise CharacterUnavailableError(character_id)
            if not row["is_active"]:
                await repository.select_active(operation.actor.user_id, character_id)
            return replace(_summary(row), is_active=True)
