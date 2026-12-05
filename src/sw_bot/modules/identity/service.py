"""Read the local identity from a trusted Telegram account identifier."""

from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert

from sw_bot.application.identity import Actor
from sw_bot.application.operations import OperationFactory
from sw_bot.database.models.auth import TelegramUser
from sw_bot.database.models.shinobi import Character
from sw_bot.database.models.workflow import CharacterProfileRequestDetail, Request
from sw_bot.database.models.workflow_support import DossierImport
from sw_bot.database.repositories.identity import IdentityRepository
from sw_bot.modules.registration.access import load_registration_state


@dataclass(frozen=True)
class OnboardingState:
    """Describe the next registration step and the relevant character or pending request."""

    state: str
    current_character_id: int | None = None
    pending_request_id: int | None = None


class IdentityService:  # pylint: disable=too-few-public-methods
    """Resolve local Telegram identities and determine their character onboarding state."""

    def __init__(self, operations: OperationFactory):
        """Bind identity operations to the application's transaction factory."""
        self._operations = operations

    async def get_actor(self, *, telegram_id: int) -> Actor:
        """Load the authenticated account and its current permissions."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            return operation.actor

    async def get_presentation_mode(self, *, telegram_id: int) -> bool:
        """Read the authenticated viewer's dossier presentation preference."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            value = (
                await operation.connection.execute(
                    sa.select(TelegramUser.is_presentation_mode).where(TelegramUser.user_id == operation.actor.user_id)
                )
            ).scalar_one()
            return bool(value)

    async def set_presentation_mode(self, *, telegram_id: int, enabled: bool) -> bool:
        """Change only the authenticated viewer's preference."""
        if not isinstance(enabled, bool):
            raise ValueError("Presentation mode must be a boolean")
        async with self._operations.by_telegram_id(telegram_id) as operation:
            await operation.connection.execute(
                sa.update(TelegramUser)
                .where(TelegramUser.user_id == operation.actor.user_id)
                .values(is_presentation_mode=enabled)
            )
            return enabled

    async def get_player_profile(self, *, telegram_id: int) -> dict:
        """Read display fields of the authenticated Telegram account."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            profile = (
                (
                    await operation.connection.execute(
                        sa.select(
                            TelegramUser.first_name,
                            TelegramUser.last_name,
                            TelegramUser.username,
                            TelegramUser.created_at,
                        ).where(TelegramUser.user_id == operation.actor.user_id)
                    )
                )
                .mappings()
                .one()
            )
            return dict(profile)

    async def ensure_user(
        self,
        *,
        telegram_id: int,
        username: str | None = None,
        first_name: str | None = None,
        last_name: str | None = None,
    ) -> Actor:
        """Upsert Telegram profile fields without altering privilege or blocking flags."""
        if isinstance(telegram_id, bool) or telegram_id <= 0:
            raise ValueError("Telegram ID must be a positive integer")
        values = {"telegram_id": telegram_id, "username": username, "first_name": first_name, "last_name": last_name}
        statement = insert(TelegramUser).values(**values)
        statement = statement.on_conflict_do_update(
            index_elements=[TelegramUser.telegram_id],
            set_={key: getattr(statement.excluded, key) for key in ("username", "first_name", "last_name")},
        )
        async with self._operations.connection_manager.transaction() as connection:
            await connection.execute(statement)
            return await IdentityRepository(connection).by_telegram_id(telegram_id)

    async def get_onboarding_state(self, *, telegram_id: int) -> OnboardingState:
        """Resolve onboarding from account status, active character, and pending or approved requests."""
        async with self._operations.connection_manager.transaction() as connection:
            actor = await IdentityRepository(connection).by_telegram_id(telegram_id)
            if actor is None:
                return OnboardingState("needs_registration")
            if actor.is_blocked:
                return OnboardingState("blocked")
            character_id = (
                await connection.execute(
                    sa.select(Character.character_id).where(
                        Character.user_id == actor.user_id, Character.status == "active"
                    )
                )
            ).scalar_one_or_none()
            if character_id is not None:
                return OnboardingState("ready", current_character_id=character_id)
            pending = (
                await connection.execute(
                    sa.select(Request.request_id)
                    .where(
                        Request.submitter_user_id == actor.user_id,
                        Request.status == "pending",
                        sa.or_(
                            sa.exists(sa.select(1).where(DossierImport.request_id == Request.request_id)),
                            sa.exists(
                                sa.select(1).where(
                                    CharacterProfileRequestDetail.request_id == Request.request_id,
                                    CharacterProfileRequestDetail.operation == "create",
                                )
                            ),
                        ),
                    )
                    .order_by(Request.request_id.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if pending is not None:
                return OnboardingState("pending", pending_request_id=pending)
            registration = await load_registration_state(connection, actor.user_id)
            if registration.state == "pending":
                return OnboardingState("registration_pending", pending_request_id=registration.request_id)
            return OnboardingState("needs_dossier" if registration.state == "approved" else "needs_registration")
