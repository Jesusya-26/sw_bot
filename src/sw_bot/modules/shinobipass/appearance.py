"""Authorize saved character presentation without touching approved profile fields."""

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.database import models as db
from sw_bot.messages import text as copy_text
from sw_bot.modules.attachments.access import require_target
from sw_bot.modules.shinobipass.access import membership_status, require_membership
from sw_bot.shared.errors.common import AccessDeniedError

THEMES = ("standard", "scroll", "shadow", "flame")


class AppearanceService:
    """Display the owner's active presentation to viewers who can already read the dossier."""

    def __init__(self, operations):
        """Bind all reads and edits to current application authorization."""
        self._operations = operations

    async def get(self, *, telegram_id: int, character_id: int, for_edit: bool = False):
        """Return no customization after expiry while retaining the saved preferences."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            await require_target(operation, "character", character_id)
            owner = (
                await operation.connection.execute(
                    sa.select(db.Character.user_id).where(db.Character.character_id == character_id)
                )
            ).scalar_one()
            if for_edit:
                if owner != operation.actor.user_id and not operation.actor.is_superadmin:
                    raise AccessDeniedError(operation.actor.user_id, "dossier_appearance")
                await require_membership(operation.connection, owner)
            if not (await membership_status(operation.connection, owner)).active:
                return None
            row = (
                (
                    await operation.connection.execute(
                        sa.select(
                            db.DossierAppearance.character_id,
                            db.DossierAppearance.theme,
                            db.DossierAppearance.title,
                            db.DossierAppearance.tagline,
                        ).where(
                            db.DossierAppearance.character_id == character_id,
                            db.DossierAppearance.use_default.is_(False),
                        )
                    )
                )
                .mappings()
                .one_or_none()
            )
            return dict(row) if row else None

    async def set(self, *, telegram_id: int, character_id: int, theme: str, title: str, tagline: str):
        """Save bounded literal presentation text for an owned character or superadmin."""
        # pylint: disable=too-many-arguments
        if theme not in THEMES:
            raise ApplicationValidationError(copy_text("shinobipass.invalid_appearance"))
        for value, maximum in ((title, 64), (tagline, 240)):
            if not isinstance(value, str) or len(value) > maximum or any(c in value for c in ("\0", "\r", "\n")):
                raise ApplicationValidationError(copy_text("shinobipass.invalid_appearance"))
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            await require_target(operation, "character", character_id, write=True, lock=True)
            owner = (
                await operation.connection.execute(
                    sa.select(db.Character.user_id).where(db.Character.character_id == character_id)
                )
            ).scalar_one()
            if owner != operation.actor.user_id and not operation.actor.is_superadmin:
                raise AccessDeniedError(operation.actor.user_id, "dossier_appearance")
            await require_membership(operation.connection, owner)
            query = sa.select(db.DossierAppearance.character_id).where(
                db.DossierAppearance.character_id == character_id
            )
            exists = (await operation.connection.execute(query)).first() is not None
            values = {"theme": theme, "title": title.strip(), "tagline": tagline.strip()}
            statement = (
                sa.update(db.DossierAppearance).where(db.DossierAppearance.character_id == character_id)
                if exists
                else sa.insert(db.DossierAppearance).values(character_id=character_id)
            )
            await operation.connection.execute(statement.values(**values, use_default=False))
            return {"character_id": character_id, **values}

    async def editor(self, *, telegram_id: int, character_id: int) -> dict:
        """Load private design variants for the owner or a superadmin."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            return await self._editor_row(operation, character_id)

    async def save_designs(  # pylint: disable=too-many-arguments
        self, *, telegram_id: int, character_id: int, revision: int, designs: list[dict], use_default: bool = False
    ) -> int:
        """Replace variants atomically while rejecting saves from an older editor tab."""
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            current = await self._editor_row(operation, character_id, lock=True)
            if current.get("editor_revision", 0) != revision:
                raise ConflictError(copy_text("shinobipass.editor.conflict"))
            table = db.DossierAppearance.__table__
            statement = (
                sa.update(table).where(table.c.character_id == character_id)
                if current
                else sa.insert(table).values(character_id=character_id, theme="standard")
            )
            await operation.connection.execute(
                statement.values(editor_revision=revision + 1, designs=designs, use_default=use_default)
            )
            return revision + 1

    @staticmethod
    async def _editor_row(operation, character_id, *, lock=False):
        """Apply the current character and owner membership rules before accessing designs."""
        await require_target(operation, "character", character_id, write=lock, lock=lock)
        owner = (
            await operation.connection.execute(
                sa.select(db.Character.user_id).where(db.Character.character_id == character_id)
            )
        ).scalar_one()
        if owner != operation.actor.user_id and not operation.actor.is_superadmin:
            raise AccessDeniedError(operation.actor.user_id, "dossier_appearance")
        await require_membership(operation.connection, owner)
        row = (
            (
                await operation.connection.execute(
                    sa.select(db.DossierAppearance.__table__).where(db.DossierAppearance.character_id == character_id)
                )
            )
            .mappings()
            .one_or_none()
        )
        return dict(row) if row is not None else {}
