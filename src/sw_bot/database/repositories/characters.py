"""Character reads and selection writes on the operation's connection."""

from sqlalchemy import select, update
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncConnection

from sw_bot.database.models.shinobi import Character


class CharacterRepository:
    """Read and update character selections within an application-owned transaction."""

    def __init__(self, connection: AsyncConnection):
        """Reuse the caller's connection so reads and writes share one transaction."""
        self._connection = connection

    @staticmethod
    def _summary_query():
        """Select only identity, affiliation and status fields needed for character selection."""
        return select(
            Character.character_id,
            Character.user_id,
            Character.name,
            Character.village_id,
            Character.rank_id,
            Character.clan_id,
            Character.status,
            Character.is_active,
        )

    async def get_active(self, user_id: int) -> RowMapping | None:
        """Return the selected character summary for the specified account, if one exists."""
        result = await self._connection.execute(
            self._summary_query().where(Character.user_id == user_id, Character.is_active.is_(True))
        )
        return result.mappings().one_or_none()

    async def get_for_update(self, character_id: int) -> RowMapping | None:
        """Lock the character row while its status or selection is being changed."""
        result = await self._connection.execute(
            self._summary_query().where(Character.character_id == character_id).with_for_update()
        )
        return result.mappings().one_or_none()

    async def select_active(self, user_id: int, character_id: int) -> None:
        """Switch the selection within the owning account without violating the unique active-selection index."""
        await self._connection.execute(
            update(Character).where(Character.user_id == user_id, Character.is_active.is_(True)).values(is_active=False)
        )
        await self._connection.execute(
            update(Character)
            .where(Character.user_id == user_id, Character.character_id == character_id)
            .values(is_active=True)
        )
