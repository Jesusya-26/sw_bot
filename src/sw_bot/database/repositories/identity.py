"""Resolve local identities and village assignments on one connection."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.sql.elements import ColumnElement

from sw_bot.application.identity import Actor
from sw_bot.database.models.auth import TelegramUser, VillageAdmin


class IdentityRepository:  # pylint: disable=too-few-public-methods
    """Read account flags and village grants through the caller's transaction."""

    def __init__(self, connection: AsyncConnection):
        """Bind the repository to a connection owned by an application operation."""
        self._connection = connection

    async def by_user_id(self, user_id: int, *, lock_user: bool = False) -> Actor | None:
        """Resolve an internal account identifier, optionally locking the account row."""
        return await self._resolve(TelegramUser.user_id == user_id, lock_user=lock_user)

    async def by_telegram_id(self, telegram_id: int, *, lock_user: bool = False) -> Actor | None:
        """Resolve an authenticated Telegram identifier, returning None for unknown users."""
        return await self._resolve(TelegramUser.telegram_id == telegram_id, lock_user=lock_user)

    async def _resolve(self, predicate: ColumnElement[bool], *, lock_user: bool) -> Actor | None:
        """Fetch the actor in one statement unless the operation takes a row lock."""
        query = select(
            TelegramUser.user_id,
            TelegramUser.is_blocked,
            TelegramUser.is_superadmin,
            TelegramUser.is_questionnaire_reviewer,
        ).where(predicate)
        if lock_user:
            # Read grants after obtaining the lock, so a wait cannot leave them on an older snapshot.
            user = (await self._connection.execute(query.with_for_update())).mappings().one_or_none()
            if user is None:
                return None
            villages = (
                await self._connection.execute(
                    select(VillageAdmin.village_id).where(VillageAdmin.user_id == user["user_id"])
                )
            ).scalars()
        else:
            rows = (
                (
                    await self._connection.execute(
                        query.add_columns(VillageAdmin.village_id).outerjoin(
                            VillageAdmin, VillageAdmin.user_id == TelegramUser.user_id
                        )
                    )
                )
                .mappings()
                .all()
            )
            if not rows:
                return None
            user = rows[0]
            villages = (row["village_id"] for row in rows if row["village_id"] is not None)
        return Actor(
            user_id=user["user_id"],
            is_blocked=user["is_blocked"],
            is_superadmin=user["is_superadmin"],
            admin_village_ids=frozenset(villages),
            is_questionnaire_reviewer=user["is_questionnaire_reviewer"],
        )
