"""One authorization and transaction boundary for shared catalog administration."""

from contextlib import asynccontextmanager

from sqlalchemy.exc import DBAPIError

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.messages import text as copy_text
from sw_bot.modules.inventory.equipment import equipment_database_error
from sw_bot.shared.errors.common import AccessDeniedError


class CatalogAdminAccess:
    """Reload the trusted actor for every operation, including resumed batch plans."""

    # This base class deliberately exposes its boundary only to scenario implementations.
    # pylint: disable=too-few-public-methods

    def __init__(self, operations):
        """Bind the catalog administrator to the application's operation factory."""
        self._operations = operations

    @asynccontextmanager
    async def _operation(self, telegram_id, *, lock_user=False):
        """Open an authorized catalog operation and optionally lock the administrator account."""
        try:
            async with self._operations.by_telegram_id(telegram_id, lock_user=lock_user) as operation:
                if not operation.actor.is_superadmin:
                    raise AccessDeniedError(operation.actor.user_id, "shared_catalog")
                yield operation
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) not in {"P0001", "23514", "23503", "23505", "22003"}:
                raise
            message = equipment_database_error(exc.orig)
            if message:
                raise ApplicationValidationError(message) from exc
            cause = exc.orig
            seen = set()
            while cause is not None and id(cause) not in seen:
                seen.add(id(cause))
                if str(cause) == "cannot remove an element stage selected by a character":
                    raise ApplicationValidationError(
                        copy_text("catalogs.admin_access.CatalogAdminAccess._operation.text_01")
                    ) from exc
                cause = cause.__cause__ or cause.__context__
            raise ApplicationValidationError(
                copy_text("catalogs.admin_access.CatalogAdminAccess._operation.text_02")
            ) from exc
