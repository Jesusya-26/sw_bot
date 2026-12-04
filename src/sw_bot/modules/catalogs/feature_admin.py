"""Manage reusable feature definitions and their current character assignments."""

import sqlalchemy as sa
from sqlalchemy.sql.functions import count as sql_count

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.database import models as db
from sw_bot.modules.catalogs.admin_access import CatalogAdminAccess
from sw_bot.modules.catalogs.admin_listing import matching_rows
from sw_bot.modules.catalogs.admin_storage import fingerprint
from sw_bot.modules.catalogs.import_contract import name_key
from sw_bot.modules.workflow.storage import add, one, utcnow
from sw_bot.shared.text import uppercase_initial

FEATURE_TYPES = {
    "unique_talent": "Уникальный талант",
    "injury": "Травма",
    "seal": "Печать",
    "curse": "Проклятие",
    "blessing": "Благословение",
    "title": "Титул",
    "other": "Другое",
}
FIELDS = ("feature_type", "name", "description")
PAGE_SIZE = 12


def _active_assignments(definition_id):
    """Return the shared filter for a feature's currently active character assignments."""
    item = db.CharacterFeature
    return item.definition_id == definition_id, item.is_active.is_(True)


def _character_names():
    """Build the character selector query with village names and Telegram usernames."""
    character = db.Character
    return (
        sa.select(character.character_id, character.name, db.Village.name.label("village"), db.TelegramUser.username)
        .join(db.TelegramUser, db.TelegramUser.user_id == character.user_id)
        .outerjoin(db.Village, db.Village.village_id == character.village_id)
    )


def _serialize_characters(rows):
    """Serialize character IDs as strings for lossless use in the web client."""
    return [{**row, "character_id": str(row["character_id"])} for row in rows]


async def _entry(connection, definition_id, *, lock=False):
    """Load an active feature definition and optionally lock it for an update."""
    model = db.FeatureDefinition
    row = await one(connection, model, model.definition_id == definition_id, lock=lock)
    if row is None or row["retired_at"] is not None:
        raise ApplicationValidationError("Особенность удалена или недоступна.")
    members = tuple(
        (
            await connection.execute(
                _character_names()
                .join(db.CharacterFeature, db.CharacterFeature.character_id == db.Character.character_id)
                .where(*_active_assignments(definition_id))
                .distinct()
                .order_by(db.Character.name, db.Character.character_id)
            )
        ).mappings()
    )
    return _snapshot(definition_id, {field: row[field] for field in FIELDS}, members)


def _snapshot(definition_id, fields, members):
    """Serialize a feature and its assignees with a revision covering the membership set."""
    return {
        "definition_id": str(definition_id),
        "revision": fingerprint([definition_id, fields, sorted(row["character_id"] for row in members)]),
        **fields,
        "characters": _serialize_characters(members),
    }


async def _lock_characters(connection, ids):
    """Use the same stable character lock order as dossier moderation."""
    rows = (
        (
            await connection.execute(
                _character_names()
                .where(db.Character.character_id.in_(ids))
                .order_by(db.Character.character_id)
                .with_for_update(of=db.Character)
            )
        )
        .mappings()
        .all()
        if ids
        else []
    )
    return {row["character_id"]: row for row in rows}


async def _replace_assignments(connection, definition_id, fields, existing, wanted):
    """Deactivate removed assignees and apply the updated feature to the selected characters."""
    assignments = db.CharacterFeature
    if removed := existing - wanted:
        await connection.execute(
            sa.update(assignments)
            .where(*_active_assignments(definition_id), assignments.character_id.in_(removed))
            .values(is_active=False, removed_at=utcnow())
        )
    if retained := existing & wanted:
        await connection.execute(
            sa.update(assignments)
            .where(*_active_assignments(definition_id), assignments.character_id.in_(retained))
            .values(**fields)
        )
    if added := wanted - existing:
        await connection.execute(
            sa.insert(assignments),
            [
                {"character_id": character_id, "definition_id": definition_id, **fields}
                for character_id in sorted(added)
            ],
        )


async def _audit(operation, definition_id, before, after):
    """Save the definition's before and after snapshots under the acting administrator."""
    await add(
        operation.connection,
        db.CatalogChange,
        actor_user_id=operation.actor.user_id,
        kind="feature",
        entry_id=definition_id,
        before=before,
        after=after,
    )


class CatalogFeatureOperations(CatalogAdminAccess):
    """Apply the shared catalog's role check to the feature catalog and its writes."""

    async def list_features(self, *, telegram_id, query, feature_type, offset):
        """Return a page of active definitions and their assignment counts."""
        model = db.FeatureDefinition
        async with self._operation(telegram_id) as operation:
            usage = (
                sa.select(sql_count(sa.distinct(db.CharacterFeature.character_id)))
                .where(*_active_assignments(model.definition_id))
                .correlate(model)
                .scalar_subquery()
            )
            statement = sa.select(
                model.definition_id, model.name, model.feature_type, usage.label("usage_count")
            ).where(model.retired_at.is_(None))
            if feature_type is not None:
                statement = statement.where(model.feature_type == feature_type)
            statement = statement.order_by(model.name, model.definition_id)
            rows = await matching_rows(operation.connection, statement, name_key(query), offset, PAGE_SIZE + 1)
            return {
                "entries": [{**row, "definition_id": str(row["definition_id"])} for row in rows[:PAGE_SIZE]],
                "has_more": len(rows) > PAGE_SIZE,
                "page_size": PAGE_SIZE,
                "types": FEATURE_TYPES,
            }

    async def search_feature_characters(self, *, telegram_id, query):
        """Find character names for assigning a feature from the shared catalog."""
        async with self._operation(telegram_id) as operation:
            statement = _character_names().order_by(db.Character.name, db.Character.character_id)
            rows = await matching_rows(operation.connection, statement, name_key(query), 0, 20)
            return _serialize_characters(rows)

    async def get_feature(self, *, telegram_id, definition_id):
        """Read an editable feature and its current assignments."""
        async with self._operation(telegram_id) as operation:
            return await _entry(operation.connection, definition_id)

    # pylint: disable-next=too-many-arguments,too-many-locals
    async def save_feature(self, *, telegram_id, definition_id, revision, fields, character_ids):
        """Save a definition and replace its assignments in one transaction."""
        fields = {**fields, "description": uppercase_initial(fields["description"])}
        wanted = set(character_ids)
        async with self._operation(telegram_id, lock_user=True) as operation:
            connection = operation.connection
            old = await _entry(connection, definition_id) if definition_id is not None else None
            prior = {int(row["character_id"]) for row in old["characters"]} if old else set()
            characters = await _lock_characters(connection, prior | wanted)
            if wanted - characters.keys():
                raise ApplicationValidationError("Один из выбранных персонажей недоступен. Проверь назначения.")
            model = db.FeatureDefinition
            if old:
                old = await _entry(connection, definition_id, lock=True)
                if old["revision"] != revision:
                    raise ConflictError("Особенность изменилась. Открой запись заново.")
                if all(old[key] == fields[key] for key in FIELDS) and prior == wanted:
                    return old
                await connection.execute(sa.update(model).where(model.definition_id == definition_id).values(**fields))
            else:
                definition_id = await add(connection, model, **fields)
            await _replace_assignments(connection, definition_id, fields, prior, wanted)
            result = await _entry(connection, definition_id)
            await _audit(operation, definition_id, old, result)
            return result

    async def delete_feature(self, *, telegram_id, definition_id, revision):
        """Retire the definition and its assignments without rewriting character history."""
        async with self._operation(telegram_id, lock_user=True) as operation:
            connection = operation.connection
            old = await _entry(connection, definition_id)
            prior = {int(row["character_id"]) for row in old["characters"]}
            await _lock_characters(connection, prior)
            old = await _entry(connection, definition_id, lock=True)
            if old["revision"] != revision:
                raise ConflictError("Особенность изменилась. Открой запись заново.")
            model = db.FeatureDefinition
            now = utcnow()
            await connection.execute(
                sa.update(model).where(model.definition_id == definition_id).values(retired_at=now)
            )
            await _replace_assignments(connection, definition_id, {}, prior, set())
            await _audit(operation, definition_id, old, {"deleted": True})
