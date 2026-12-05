"""Scoped dossier projections, independent of Telegram presentation."""

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import or_, select

from sw_bot.application.character_access import require_character_access, visible_character
from sw_bot.application.errors import CharacterNotFoundError
from sw_bot.application.identity import Actor
from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.shared.errors.common import AccessDeniedError

from .dossier_projection import DossierProjection
from .player_statistics import PlayerStatistics

ARCHIVED_CHARACTER_STATUSES = ("dead", "archived", "rejected")


@dataclass(frozen=True)
class CharacterCard:  # pylint: disable=too-many-instance-attributes
    """Roster and selection data, with an explicit flag for private dossier access."""

    character_id: int
    name: str
    village_id: int | None
    status: str
    profile_version: int
    can_open_dossier: bool = True
    profile_url: str | None = None
    rank_name: str | None = None
    village_name: str | None = None


@dataclass(frozen=True)
class RosterFilters:
    """Additional catalog restrictions for the administrator roster."""

    rank_id: int | None = None
    clan_id: int | None = None
    class_id: int | None = None


@dataclass(frozen=True)
class DossierView:
    """Authorized character identity and the requested dossier section projections."""

    character_id: int
    name: str
    village_id: int | None
    status: str
    profile_version: int
    sections: dict[str, Any] = field(default_factory=dict)


def _visibility(actor: Actor):
    """Filter roster membership; private dossier access is evaluated separately."""
    if actor.is_superadmin:
        return True
    return or_(db.Character.user_id == actor.user_id, db.Character.village_id.in_(actor.admin_village_ids))


def _require_roster_admin(actor: Actor):
    """Keep administration-specific filters out of the player application."""
    if not (actor.is_superadmin or actor.admin_village_ids):
        raise AccessDeniedError(actor.user_id, "characters")


def character_profile_query():
    """Read profile labels from the same statement as the authorized character identity."""
    return (
        select(
            db.Character,
            db.Village.name.label("village"),
            db.Rank.name.label("rank"),
            db.Clan.name.label("clan"),
        )
        .select_from(db.Character)
        .outerjoin(db.Village, db.Village.village_id == db.Character.village_id)
        .outerjoin(db.Rank, db.Rank.rank_id == db.Character.rank_id)
        .outerjoin(db.Clan, db.Clan.clan_id == db.Character.clan_id)
    )


class CharacterReadService:
    """Read character projections after checking the caller's current access."""

    def __init__(self, operations: OperationFactory):
        """Bind the read service to actor-scoped database operations."""
        self._operations = operations

    async def get_current(self, *, telegram_id: int) -> CharacterCard | None:
        """Return the caller's active character, or no card if none exists."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            row = (
                (
                    await operation.connection.execute(
                        self._cards().where(
                            db.Character.user_id == operation.actor.user_id, db.Character.status == "active"
                        )
                    )
                )
                .mappings()
                .one_or_none()
            )
            return CharacterCard(**row) if row else None

    async def get_player_statistics(self, *, telegram_id: int, character_id: int | None = None):
        """Return activity over the caller's own characters or a selected one."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            return await PlayerStatistics(operation.connection, operation.actor.user_id, character_id).summary()

    async def get_player_statistics_history(
        self, *, telegram_id: int, kind: str, character_id: int | None = None, offset: int = 0
    ):
        """Page through one activity category in the same private profile scope."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            return await PlayerStatistics(operation.connection, operation.actor.user_id, character_id).history(
                kind, offset
            )

    @staticmethod
    def _cards():
        """Select the stable identity fields shared by roster and dossier queries."""
        return select(
            db.Character.character_id,
            db.Character.name,
            db.Character.village_id,
            db.Character.status,
            db.Character.profile_version,
        )

    async def list_visible(
        self,
        *,
        telegram_id: int,
        search: str = "",
        cursor: int = 0,
        limit: int = 10,
        village_id: int | None = None,
        archived: bool = False,
        filters: RosterFilters | None = None,
    ) -> tuple[CharacterCard, ...]:
        # pylint: disable=too-many-arguments
        """Page through visible roster entries and annotate their private access flags."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            query = (
                self._cards()
                .add_columns(
                    visible_character(operation.actor).label("can_open_dossier"),
                    db.TelegramUser.telegram_id,
                    db.Rank.name.label("rank_name"),
                    db.Village.name.label("village_name"),
                )
                .join(db.TelegramUser, db.TelegramUser.user_id == db.Character.user_id)
                .outerjoin(db.Rank, db.Rank.rank_id == db.Character.rank_id)
                .outerjoin(db.Village, db.Village.village_id == db.Character.village_id)
                .where(_visibility(operation.actor), db.Character.character_id > max(0, cursor))
            )
            if search:
                query = query.where(db.Character.name.icontains(search[:128], autoescape=True))
            if village_id is not None:
                query = query.where(db.Character.village_id == village_id)
            if filters is not None:
                _require_roster_admin(operation.actor)
                if filters.rank_id is not None:
                    query = query.where(db.Character.rank_id == filters.rank_id)
                # A roster card can be visible even when its private dossier is protected.
                if filters.clan_id is not None:
                    query = query.where(visible_character(operation.actor), db.Character.clan_id == filters.clan_id)
                if filters.class_id is not None:
                    acquisition = (
                        select(1)
                        .where(
                            db.CharacterClass.character_id == db.Character.character_id,
                            db.CharacterClass.class_id == filters.class_id,
                            db.CharacterClass.is_active.is_(True),
                        )
                        .exists()
                    )
                    query = query.where(visible_character(operation.actor), acquisition)
            if archived:
                query = query.where(db.Character.status.in_(ARCHIVED_CHARACTER_STATUSES))
            else:
                query = query.where(db.Character.status == "active")
            rows = (
                await operation.connection.execute(
                    query.order_by(db.Character.character_id).limit(min(20, max(1, limit)))
                )
            ).mappings()
            cards = []
            for row in rows:
                values = dict(row)
                values["profile_url"] = f"tg://user?id={values.pop('telegram_id')}"
                cards.append(CharacterCard(**values))
            return tuple(cards)

    async def roster_choices(self, *, telegram_id: int) -> dict:
        """Return named filters drawn from the viewer's visible roster."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            actor = operation.actor
            _require_roster_admin(actor)
            private = visible_character(actor)
            listed = db.Character.status.in_(("active", *ARCHIVED_CHARACTER_STATUSES))
            tables = (
                ("village_id", db.Village, db.Village.village_id, db.Character.village_id, _visibility(actor)),
                ("rank_id", db.Rank, db.Rank.rank_id, db.Character.rank_id, _visibility(actor)),
                ("clan_id", db.Clan, db.Clan.clan_id, db.Character.clan_id, private),
            )
            result = {}
            for key, model, identifier, reference, scope in tables:
                rows = await operation.connection.execute(
                    select(identifier, model.name)
                    .select_from(db.Character)
                    .join(model, identifier == reference)
                    .where(scope, listed)
                    .distinct()
                    .order_by(model.name, identifier)
                )
                result[key] = [{"id": str(value), "name": name} for value, name in rows]
            classes = await operation.connection.execute(
                select(db.ShinobiClass.class_id, db.ShinobiClass.name)
                .select_from(db.Character)
                .join(db.CharacterClass, db.CharacterClass.character_id == db.Character.character_id)
                .join(db.ShinobiClass, db.ShinobiClass.class_id == db.CharacterClass.class_id)
                .where(private, listed, db.CharacterClass.is_active.is_(True))
                .distinct()
                .order_by(db.ShinobiClass.name, db.ShinobiClass.class_id)
            )
            result["class_id"] = [{"id": str(value), "name": name} for value, name in classes]
            return result

    async def list_archived(self, *, telegram_id: int, cursor: int = 0) -> tuple[CharacterCard, ...]:
        """Read the next page of visible inactive characters."""
        return await self.list_visible(telegram_id=telegram_id, cursor=cursor, archived=True)

    async def get_dossier(
        self,
        *,
        telegram_id: int,
        character_id: int,
        sections: tuple[str, ...] | None = None,
        administrative: bool = False,
    ) -> DossierView:
        """Read a private dossier after checking current ownership and village scope.

        Omit sections for a complete export. Pass an empty tuple to obtain the
        authorized character identity and version without reading section data.
        """
        async with self._operations.by_telegram_id(telegram_id) as operation:
            connection = operation.connection
            statement = (
                character_profile_query()
                if sections is None or "profile" in sections
                else self._cards().add_columns(db.Character.user_id, db.Character.clan_id)
            )
            character = (
                (await connection.execute(statement.where(db.Character.character_id == character_id)))
                .mappings()
                .one_or_none()
            )
            if character is None:
                raise CharacterNotFoundError(character_id)
            await require_character_access(connection, operation.actor, character, admin=administrative)
            projection = DossierProjection(connection, operation.actor, character)
            return DossierView(
                character_id=character_id,
                name=character["name"],
                village_id=character["village_id"],
                status=character["status"],
                profile_version=character["profile_version"],
                sections=await projection.build(sections),
            )

    async def get_section(self, *, telegram_id: int, character_id: int, section: str):
        """Return one named section under the same policy as the complete dossier."""
        dossier = await self.get_dossier(telegram_id=telegram_id, character_id=character_id, sections=(section,))
        return dossier.sections[section]

    async def get_source(self, *, telegram_id: int, character_id: int) -> tuple[dict, ...]:
        """Return the original dossier sources to a caller with private access."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            character = (
                (
                    await operation.connection.execute(
                        select(db.Character).where(db.Character.character_id == character_id)
                    )
                )
                .mappings()
                .one_or_none()
            )
            if character is None:
                raise CharacterNotFoundError(character_id)
            await require_character_access(operation.connection, operation.actor, character)
            rows = (
                await operation.connection.execute(
                    select(db.DossierSource)
                    .join(db.DossierImportSource, db.DossierImportSource.source_id == db.DossierSource.source_id)
                    .where(db.DossierImportSource.request_id == character["creation_request_id"])
                )
            ).mappings()
            return tuple(dict(row) for row in rows)

    async def get_wallet(self, *, telegram_id: int, character_id: int):
        """Return the character balance while loading only the wallet section."""
        return await self.get_section(telegram_id=telegram_id, character_id=character_id, section="wallet")

    async def list_wallet_transactions(
        self, *, telegram_id: int, character_id: int, cursor: int = 0
    ) -> tuple[dict, ...]:
        """Page through the authorized character's ledger in transaction order."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            character = (
                (
                    await operation.connection.execute(
                        select(db.Character.character_id, db.Character.user_id, db.Character.village_id).where(
                            db.Character.character_id == character_id
                        )
                    )
                )
                .mappings()
                .one_or_none()
            )
            if character is None:
                raise CharacterNotFoundError(character_id)
            await require_character_access(operation.connection, operation.actor, character)
            rows = (
                await operation.connection.execute(
                    select(db.WalletTransaction)
                    .where(
                        db.WalletTransaction.character_id == character_id,
                        db.WalletTransaction.wallet_transaction_id > cursor,
                    )
                    .order_by(db.WalletTransaction.wallet_transaction_id)
                    .limit(10)
                )
            ).mappings()
            return tuple(dict(row) for row in rows)
