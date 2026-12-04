"""Explicit superadministrator-only account management and local bootstrap."""

from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import delete, func, literal, or_, select, update
from sqlalchemy.dialects.postgresql import insert

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.application.operations import OperationFactory
from sw_bot.database.models import Character, TelegramUser, Village, VillageAdmin
from sw_bot.messages import text as copy_text
from sw_bot.modules.notifications.events import ADMIN_GRANTED, PASS_REVOKED, enqueue_event
from sw_bot.modules.shinobipass.access import active_membership, membership_status
from sw_bot.shared.errors.common import AccessDeniedError, EntityNotFoundById


@dataclass(frozen=True)
class UserView:  # pylint: disable=too-many-instance-attributes
    """Expose account fields used by the superadministrator's user list."""

    user_id: int
    telegram_id: int
    username: str | None
    first_name: str | None
    is_blocked: bool
    is_superadmin: bool
    last_name: str | None = None
    is_questionnaire_reviewer: bool = False
    is_village_admin: bool = False
    village_names: tuple[str, ...] = ()


@dataclass(frozen=True)
class UserListFilters:
    """Restrictions applied to the full account directory before pagination."""

    role: str | None = None
    status: str | None = None
    village_id: int | None = None
    membership: str | None = None

    def apply(self, query):
        """Filter by account flags, village assignments and effective subscription access."""
        grants = select(1).where(VillageAdmin.user_id == TelegramUser.user_id)
        village_admin = grants.exists()
        if self.role == "superadmin":
            query = query.where(TelegramUser.is_superadmin.is_(True))
        elif self.role == "village_admin":
            query = query.where(village_admin)
        elif self.role == "reviewer":
            query = query.where(TelegramUser.is_questionnaire_reviewer.is_(True))
        elif self.role == "player":
            query = query.where(
                TelegramUser.is_superadmin.is_(False),
                TelegramUser.is_questionnaire_reviewer.is_(False),
                ~village_admin,
            )
        if self.status is not None:
            query = query.where(TelegramUser.is_blocked.is_(self.status == "blocked"))
        if self.village_id is not None:
            assigned = grants.where(VillageAdmin.village_id == self.village_id).exists()
            resident = (
                select(1)
                .where(
                    Character.user_id == TelegramUser.user_id,
                    Character.status == "active",
                    Character.village_id == self.village_id,
                )
                .exists()
            )
            query = query.where(assigned if self.role == "village_admin" else or_(assigned, resident))
        if self.membership is not None:
            active = active_membership(TelegramUser.user_id)
            query = query.where(active if self.membership == "active" else ~active)
        return query


def _require_superadmin(actor):
    """Reject administrative account actions from actors without global privileges."""
    if not actor.is_superadmin:
        raise AccessDeniedError(actor.user_id, "administration")


class AdministrationService:
    """Manage village grants and account blocks for authenticated superadministrators."""

    def __init__(self, operations: OperationFactory):
        """Bind account commands to the application's authenticated database operations."""
        self._operations = operations

    async def list_users(  # pylint: disable=too-many-arguments
        self,
        *,
        telegram_id: int,
        cursor: int = 0,
        search: str = "",
        limit: int = 10,
        filters: UserListFilters | None = None,
    ) -> tuple[UserView, ...]:
        """Return accounts after the cursor, optionally searching by name or username."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            _require_superadmin(operation.actor)
            query = select(
                TelegramUser.user_id,
                TelegramUser.telegram_id,
                TelegramUser.username,
                TelegramUser.first_name,
                TelegramUser.last_name,
                TelegramUser.is_blocked,
                TelegramUser.is_superadmin,
                TelegramUser.is_questionnaire_reviewer,
            ).where(TelegramUser.user_id > max(0, cursor))
            search = search.strip()[:128]
            if search:
                if search.startswith("@"):
                    query = query.where(TelegramUser.username.icontains(search.removeprefix("@"), autoescape=True))
                else:
                    full_name = func.trim(
                        func.coalesce(TelegramUser.first_name, "")
                        + literal(" ")
                        + func.coalesce(TelegramUser.last_name, "")
                    )
                    query = query.where(
                        or_(
                            TelegramUser.username.icontains(search, autoescape=True),
                            full_name.icontains(search, autoescape=True),
                        )
                    )
            if filters is not None:
                query = filters.apply(query)
            accounts = (
                (await operation.connection.execute(query.order_by(TelegramUser.user_id).limit(min(max(limit, 1), 51))))
                .mappings()
                .all()
            )
            village_names = defaultdict(list)
            if accounts:
                grants = await operation.connection.execute(
                    select(VillageAdmin.user_id, Village.name)
                    .join(Village, Village.village_id == VillageAdmin.village_id)
                    .where(VillageAdmin.user_id.in_([account["user_id"] for account in accounts]))
                    .order_by(Village.name, Village.village_id)
                )
                for user_id, name in grants:
                    village_names[user_id].append(name)
            return tuple(
                UserView(
                    **row,
                    is_village_admin=bool(village_names[row["user_id"]]),
                    village_names=tuple(village_names[row["user_id"]]),
                )
                for row in accounts
            )

    async def user_directory_villages(self, *, telegram_id: int) -> list[dict]:
        """Return village labels available for account filtering and role assignment."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            _require_superadmin(operation.actor)
            rows = await operation.connection.execute(
                select(Village.village_id, Village.name).order_by(Village.name, Village.village_id)
            )
            return [{"id": str(village_id), "name": name} for village_id, name in rows]

    async def get_user(self, *, telegram_id: int, user_id: int) -> dict:
        """Read one account together with the villages it currently administers."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            _require_superadmin(operation.actor)
            row = (
                (await operation.connection.execute(select(TelegramUser).where(TelegramUser.user_id == user_id)))
                .mappings()
                .one_or_none()
            )
            if row is None:
                raise EntityNotFoundById(user_id, "user")
            result = dict(row)
            result["villages"] = [
                dict(village)
                for village in (
                    await operation.connection.execute(
                        select(Village.village_id, Village.name)
                        .join(VillageAdmin)
                        .where(VillageAdmin.user_id == user_id)
                    )
                ).mappings()
            ]
            return result

    async def grant_village_admin(self, *, telegram_id: int, user_id: int, village_id: int) -> None:
        """Grant administration of an existing village; repeating the grant has no effect."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            _require_superadmin(operation.actor)
            connection = operation.connection
            await self._target(connection, user_id)
            village = (
                await connection.execute(select(Village.name).where(Village.village_id == village_id))
            ).scalar_one_or_none()
            if village is None:
                raise EntityNotFoundById(village_id, "village")
            grant = await connection.execute(
                insert(VillageAdmin)
                .values(user_id=user_id, village_id=village_id)
                .on_conflict_do_nothing(index_elements=[VillageAdmin.user_id, VillageAdmin.village_id])
                .returning(VillageAdmin.user_id)
            )
            if grant.scalar_one_or_none() is not None:
                await enqueue_event(connection, user_id, ADMIN_GRANTED, {"village_id": village_id, "village": village})

    async def revoke_village_admin(self, *, telegram_id: int, user_id: int, village_id: int) -> None:
        """Remove the user's grant for one village without changing their other grants."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            _require_superadmin(operation.actor)
            await self._target(operation.connection, user_id)
            removed = await operation.connection.execute(
                delete(VillageAdmin)
                .where(VillageAdmin.user_id == user_id, VillageAdmin.village_id == village_id)
                .returning(VillageAdmin.user_id)
            )
            if (
                removed.scalar_one_or_none() is not None
                and not (await membership_status(operation.connection, user_id)).active
            ):
                await enqueue_event(operation.connection, user_id, PASS_REVOKED, {})

    async def grant_questionnaire_reviewer(self, *, telegram_id: int, user_id: int) -> None:
        """Allow the target to review registration links across villages."""
        await self._set_questionnaire_reviewer(telegram_id, user_id, True)

    async def revoke_questionnaire_reviewer(self, *, telegram_id: int, user_id: int) -> None:
        """Remove registration review access independently of other grants."""
        await self._set_questionnaire_reviewer(telegram_id, user_id, False)

    async def _set_questionnaire_reviewer(self, telegram_id: int, user_id: int, enabled: bool) -> None:
        """Lock the account and persist the role change in a superadmin operation."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            _require_superadmin(operation.actor)
            await self._target(operation.connection, user_id)
            await operation.connection.execute(
                update(TelegramUser).where(TelegramUser.user_id == user_id).values(is_questionnaire_reviewer=enabled)
            )

    @staticmethod
    async def _target(connection, user_id: int):
        """Lock and return an existing account before changing its access."""
        row = (
            (
                await connection.execute(
                    select(TelegramUser.user_id, TelegramUser.is_blocked, TelegramUser.is_superadmin)
                    .where(TelegramUser.user_id == user_id)
                    .with_for_update()
                )
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise EntityNotFoundById(user_id, "user")
        return row

    async def block_user(self, *, telegram_id: int, user_id: int) -> None:
        """Disable an account without removing its profile or stored grants."""
        await self._set_blocked(telegram_id, user_id, True)

    async def unblock_user(self, *, telegram_id: int, user_id: int) -> None:
        """Restore a blocked account's access using its existing grants."""
        await self._set_blocked(telegram_id, user_id, False)

    async def _set_blocked(self, telegram_id: int, user_id: int, blocked: bool) -> None:
        """Serialize block changes and keep at least one superadministrator available."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            _require_superadmin(operation.actor)
            supers = (
                (
                    await operation.connection.execute(
                        select(TelegramUser.user_id, TelegramUser.is_blocked)
                        .where(TelegramUser.is_superadmin.is_(True))
                        .order_by(TelegramUser.user_id)
                        .with_for_update()
                    )
                )
                .mappings()
                .all()
            )
            if next((row["is_blocked"] for row in supers if row["user_id"] == operation.actor.user_id), True):
                raise AccessDeniedError(operation.actor.user_id, "administration")
            target = await self._target(operation.connection, user_id)
            if (
                blocked
                and target["is_superadmin"]
                and not any(row["user_id"] != user_id and not row["is_blocked"] for row in supers)
            ):
                raise ApplicationValidationError(
                    copy_text("administration.service.AdministrationService._set_blocked.text_01")
                )
            await operation.connection.execute(
                update(TelegramUser).where(TelegramUser.user_id == user_id).values(is_blocked=blocked)
            )

    async def bootstrap_superadmin(self, *, telegram_id: int) -> int:
        """Local CLI entrypoint; never called by a Telegram handler."""
        if isinstance(telegram_id, bool) or not isinstance(telegram_id, int) or telegram_id <= 0:
            raise ApplicationValidationError(
                copy_text("administration.service.AdministrationService.bootstrap_superadmin.text_01")
            )
        statement = insert(TelegramUser).values(telegram_id=telegram_id, is_superadmin=True)
        statement = statement.on_conflict_do_update(
            index_elements=[TelegramUser.telegram_id],
            set_={"is_superadmin": True},
            where=TelegramUser.is_superadmin.is_(False),
        ).returning(TelegramUser.user_id)
        async with self._operations.connection_manager.transaction() as connection:
            promoted = (await connection.execute(statement)).scalar_one_or_none()
            if promoted is not None:
                await enqueue_event(connection, promoted, ADMIN_GRANTED, {})
                return promoted
            return (
                await connection.execute(select(TelegramUser.user_id).where(TelegramUser.telegram_id == telegram_id))
            ).scalar_one()
