"""Resolve an actor and execute one scenario within a master transaction."""

from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncConnection

from sw_bot.application.errors import UnknownActorError
from sw_bot.application.identity import Actor
from sw_bot.application.policies import require_unblocked
from sw_bot.database.repositories.identity import IdentityRepository


class TransactionManager(Protocol):  # pylint: disable=too-few-public-methods
    """Provide a transaction to application services without exposing pool management."""

    def transaction(self) -> AbstractAsyncContextManager[AsyncConnection]:
        """Open a connection and own the commit or rollback of its transaction."""


@dataclass(frozen=True)
class OperationContext:
    """Pair an authorized actor with the connection that owns the scenario's transaction."""

    connection: AsyncConnection
    actor: Actor


class OperationFactory:
    """The caller provides a trusted identity, never role or privilege flags."""

    def __init__(self, connection_manager: TransactionManager):
        """Bind all operation scopes to the process-owned transaction manager."""
        self._connection_manager = connection_manager

    @property
    def connection_manager(self) -> TransactionManager:
        """Transaction owner for registration and background application work."""
        return self._connection_manager

    @asynccontextmanager
    async def by_user_id(self, user_id: int, *, lock_user: bool = False) -> AsyncIterator[OperationContext]:
        """Open a scenario for a trusted internal account identifier.

        When requested, lock the account until the operation finishes. The
        transaction commits on normal exit and rolls back if the caller raises.
        """
        async with self._connection_manager.transaction() as connection:
            actor = await IdentityRepository(connection).by_user_id(user_id, lock_user=lock_user)
            yield self._context(connection, actor)

    @asynccontextmanager
    async def by_telegram_id(self, telegram_id: int, *, lock_user: bool = False) -> AsyncIterator[OperationContext]:
        """Open a scenario for the Telegram identity authenticated by the transport.

        Resolve roles within the scenario's transaction and reject unknown or
        blocked accounts before yielding it. The lock option serializes account
        changes for callers that require it.
        """
        async with self._connection_manager.transaction() as connection:
            actor = await IdentityRepository(connection).by_telegram_id(telegram_id, lock_user=lock_user)
            yield self._context(connection, actor)

    @staticmethod
    def _context(connection: AsyncConnection, actor: Actor | None) -> OperationContext:
        """Reject missing and blocked accounts before handing a connection to the application."""
        if actor is None:
            raise UnknownActorError()
        require_unblocked(actor)
        return OperationContext(connection, actor)
