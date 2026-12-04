"""Authorize, preview, and atomically audit native village administration."""

from datetime import datetime, timezone
from uuid import uuid4

import sqlalchemy as sa

from sw_bot.application.errors import ConflictError
from sw_bot.application.operations import OperationFactory
from sw_bot.application.policies import require_village_admin
from sw_bot.database import models as db
from sw_bot.messages import text as copy_text
from sw_bot.modules.notifications.events import TEAM_ROSTER_CHANGED, enqueue_event
from sw_bot.modules.villages.administration_fields import (
    FIELDS,
    SECTIONS,
    digest,
    integer,
    invalid,
    text,
    validate_patch,
)
from sw_bot.modules.world_map.buildings import LEGACY_ORIGIN, building_location, check_placement, write_placement
from sw_bot.shared.errors.common import AccessDeniedError, EntityNotFoundById

# Public commands keep the complete authorized aggregate in one transaction.
# pylint: disable=too-many-arguments,too-many-positional-arguments


_TARGETS = {
    "profile": (db.Village, "village_id"),
    "buildings": (db.VillageBuilding, "village_building_id"),
    "teams": (db.Team, "team_id"),
    "documents": (db.VillageDocument, "village_document_id"),
    "organizations": (db.VillageDocument, "village_document_id"),
}
_MEMBERS = {
    "buildings": (db.BuildingStaff, "village_building_id"),
    "teams": (db.TeamMember, "team_id"),
    "organizations": (db.OrganizationMember, "village_document_id"),
}


async def _notify_team_roster(connection, before, after):
    """Notify owners in the old and new roster once if the composition or roles changed."""
    previous = {member["character_id"]: member["role"] for member in before.get("members", [])}
    current = {member["character_id"]: member["role"] for member in after.get("members", [])}
    if previous == current:
        return
    owners = (
        await connection.execute(
            sa.select(db.Character.user_id)
            .join(db.TelegramUser, db.TelegramUser.user_id == db.Character.user_id)
            .where(
                db.Character.character_id.in_(previous.keys() | current.keys()), db.TelegramUser.is_blocked.is_(False)
            )
            .distinct()
        )
    ).scalars()
    team = after.get("name") or before["name"]
    message = (
        copy_text("notifications.team.deleted", team=team)
        if after.get("delete")
        else copy_text("notifications.team.roster_changed", team=team)
    )
    for owner in owners:
        await enqueue_event(connection, owner, TEAM_ROSTER_CHANGED, {"text": message})


class VillageAdministrationService:
    """Keep editable fields and registered membership inside the actor's village."""

    def __init__(self, operations: OperationFactory):
        """Bind administrative commands to the shared authenticated transaction factory."""
        self._operations = operations

    @staticmethod
    async def _village(operation, village_id, section, *, lock=False):
        """Authorize village management and load the requested village, optionally under a lock."""
        integer(village_id, "village_id", minimum=1)
        require_village_admin(operation.actor, village_id)
        if not isinstance(section, str) or section not in SECTIONS:
            invalid("Неизвестный раздел деревни.")
        query = sa.select(db.Village).where(db.Village.village_id == village_id)
        row = (await operation.connection.execute(query.with_for_update() if lock else query)).mappings().one_or_none()
        if row is None:
            raise EntityNotFoundById(village_id, "village")
        enabled_field = {"buildings": "buildings_enabled", "treasury": "budget_enabled"}.get(section)
        if enabled_field and not row[enabled_field]:
            raise AccessDeniedError(village_id, section)
        if section == "awareness" and row["code"] == "suna":
            raise AccessDeniedError(village_id, section)
        return dict(row)

    @staticmethod
    def _target(section, village_id, entry_id):
        """Resolve an editable record by village scope and section identifier."""
        model, primary_key = _TARGETS[section]
        predicate = sa.and_(model.village_id == village_id, getattr(model, primary_key) == entry_id)
        if section in {"documents", "organizations"}:
            predicate = sa.and_(
                predicate, model.kind == "organization" if section == "organizations" else model.kind != "organization"
            )
        return model, primary_key, predicate

    @staticmethod
    def _defaults(section, village, entry_id):
        """Return initial field values for an editor creating a new record."""
        if section == "buildings":
            return {
                "name": "",
                "description": None,
                "effect": None,
                "map_x": None,
                "map_y": None,
                "map_placement": None,
                "building_type_id": None,
                "status": "planned",
                "members": [],
            }
        if section == "teams":
            return {"name": "", "description": None, "specialization": None, "status": "active", "members": []}
        if section in {"documents", "organizations"}:
            values = {"title": "", "body": None, "is_private": False, "delete": False}
            values.update({"members": []} if section == "organizations" else {"kind": "document"})
            return values
        if section == "awareness":
            return {"target_village_id": entry_id, "value": 0}
        if section == "treasury":
            balance = village["budget_ryo"] if village["budget_confirmed_at"] is not None else None
            return {"budget_ryo": balance, "amount_ryo": 0, "description": ""}
        return {field: village[field] for field in FIELDS[section]}

    async def _state(self, connection, village, section, entry_id, *, lock=False):
        """Capture the current editable values and whether the selected record exists."""
        if entry_id is not None:
            integer(entry_id, "entry_id", minimum=1)
        values = self._defaults(section, village, entry_id)
        if section in {"profile", "treasury"}:
            if entry_id is not None and entry_id != village["village_id"]:
                raise EntityNotFoundById(entry_id, section)
            return values, True
        if entry_id is None:
            return values, False
        if section == "awareness":
            target = (
                await connection.execute(sa.select(db.Village.code).where(db.Village.village_id == entry_id))
            ).scalar_one_or_none()
            if target is None or target == "suna" or entry_id == village["village_id"]:
                raise EntityNotFoundById(entry_id, section)
            query = sa.select(db.VillageAwareness).where(
                db.VillageAwareness.source_village_id == village["village_id"],
                db.VillageAwareness.target_village_id == entry_id,
            )
            row = (await connection.execute(query.with_for_update() if lock else query)).mappings().one_or_none()
            if row is not None:
                values["value"] = row["value"]
            return values, row is not None
        model, _, predicate = self._target(section, village["village_id"], entry_id)
        query = sa.select(model).where(predicate)
        row = (await connection.execute(query.with_for_update() if lock else query)).mappings().one_or_none()
        if row is None:
            raise EntityNotFoundById(entry_id, section)
        values.update(
            {field: row[field] for field in FIELDS[section] if field not in {"members", "delete", "map_placement"}}
        )
        if section == "buildings":
            values["map_placement"] = await building_location(
                connection, entry_id, map_x=row["map_x"], map_y=row["map_y"]
            )
        if section in _MEMBERS:
            member_model, key = _MEMBERS[section]
            query = (
                sa.select(member_model.character_id, member_model.role)
                .where(getattr(member_model, key) == entry_id)
                .order_by(member_model.character_id)
            )
            values["members"] = [
                dict(row) for row in (await connection.execute(query.with_for_update() if lock else query)).mappings()
            ]
        return values, True

    @staticmethod
    def _revision(village, section, entry_id, values):
        """Derive a revision from the scoped record, section and current values."""
        return digest({"village": village, "section": section, "entry_id": entry_id, "values": values})

    async def _editor(self, connection, village, section, entry_id):
        """Describe the permitted fields and the revision required to submit an edit."""
        values, _ = await self._state(connection, village, section, entry_id)
        result = {
            "section": section,
            "entry_id": entry_id,
            "values": values,
            "revision": self._revision(village, section, entry_id, values),
        }
        if section == "buildings":
            code = (
                await connection.execute(
                    sa.select(db.BuildingType.code).where(
                        db.BuildingType.building_type_id == values["building_type_id"]
                    )
                )
            ).scalar_one_or_none()
            result["supports_members"] = code == "operational"
            if not result["supports_members"]:
                values["members"] = []
        if section in _MEMBERS:
            ids = [member["character_id"] for member in values["members"]]
            names = (
                (
                    await connection.execute(
                        sa.select(db.Character.character_id, db.Character.name).where(
                            db.Character.character_id.in_(ids)
                        )
                    )
                ).mappings()
                if ids
                else []
            )
            result["member_names"] = {str(row["character_id"]): row["name"] for row in names}
        references = {}
        for field, model, key, name in (
            ("building_type_id", db.BuildingType, db.BuildingType.building_type_id, db.BuildingType.name),
            ("target_village_id", db.Village, db.Village.village_id, db.Village.name),
        ):
            if values.get(field) is not None:
                references[field] = (
                    await connection.execute(sa.select(name).select_from(model).where(key == values[field]))
                ).scalar_one_or_none()
        result["reference_names"] = references
        return result

    async def get_editor(self, *, telegram_id, village_id, section, entry_id=None):
        """Open an authorized editor for the chosen village section or record."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            village = await self._village(operation, village_id, section)
            return await self._editor(operation.connection, village, section, entry_id)

    async def _validate_relations(self, connection, village, section, entry_id, after, patch, *, lock):
        """Check submitted references, roster eligibility and village-specific constraints."""
        if "members" in patch:
            ids = [member["character_id"] for member in after["members"]]
            if ids:
                query = (
                    sa.select(db.Character.character_id)
                    .where(
                        db.Character.character_id.in_(ids),
                        db.Character.village_id == village["village_id"],
                        db.Character.status == "active",
                    )
                    .order_by(db.Character.character_id)
                )
                actual = set((await connection.execute(query.with_for_update() if lock else query)).scalars())
                if actual != set(ids):
                    invalid("В состав можно включать только действующих персонажей этой деревни.")
        if section == "buildings":
            if (
                await connection.execute(
                    sa.select(db.BuildingType.building_type_id).where(
                        db.BuildingType.building_type_id == after["building_type_id"]
                    )
                )
            ).scalar_one_or_none() is None:
                invalid("Неизвестный тип здания.")
            building_type = (
                await connection.execute(
                    sa.select(db.BuildingType.code).where(db.BuildingType.building_type_id == after["building_type_id"])
                )
            ).scalar_one()
            if building_type == "complex":
                invalid("Выберите тип отдельного сооружения.")
            if after.get("members") and building_type != "operational":
                invalid("Состав может быть только у оперативного здания.")
            if (after.get("map_x") is None) != (after.get("map_y") is None):
                invalid("Укажите обе координаты клетки или очистите обе.")
        if section == "awareness":
            target_id = after["target_village_id"]
            if target_id == village["village_id"] or entry_id is not None and target_id != entry_id:
                invalid("Некорректная целевая деревня.")
            target = (
                await connection.execute(sa.select(db.Village.code).where(db.Village.village_id == target_id))
            ).scalar_one_or_none()
            if target is None or target == "suna":
                invalid("Для этой деревни осведомлённость недоступна.")
            if entry_id is None:
                query = sa.select(db.VillageAwareness.target_village_id).where(
                    db.VillageAwareness.source_village_id == village["village_id"],
                    db.VillageAwareness.target_village_id == target_id,
                )
                existing = (await connection.execute(query.with_for_update() if lock else query)).scalar_one_or_none()
                if existing is not None:
                    raise ConflictError(
                        copy_text("villages.administration.VillageAdministrationService._validate_relations.text_01")
                    )
        if section == "treasury":
            if village["budget_confirmed_at"] is None:
                invalid("Баланс казны ещё не подтверждён.")
            integer(village["budget_ryo"] + after["amount_ryo"], "budget_ryo")

    async def _prepare(self, operation, village, section, entry_id, values, expected_revision, *, lock=False):
        """Validate a revision-bound patch and project its final values and balance."""
        before, exists = await self._state(operation.connection, village, section, entry_id, lock=lock)
        revision = self._revision(village, section, entry_id, before)
        if not isinstance(expected_revision, str) or expected_revision != revision:
            raise ConflictError(copy_text("villages.administration.VillageAdministrationService._prepare.text_01"))
        patch = validate_patch(section, values)
        if patch.get("delete"):
            if not exists or entry_id is None:
                invalid("Можно удалить только существующую запись.")
            return before, {"delete": True}, patch, revision, exists
        after = {**before, **patch}
        if section == "buildings":
            if "map_placement" in patch:
                # The canonical placement supersedes legacy coordinates.
                after.update(map_x=None, map_y=None)
                if after["map_placement"] is not None:
                    if after["status"] == "archived":
                        invalid("Архивное сооружение нельзя разместить на карте.")
                    await check_placement(operation.connection, village, after["map_placement"], building_id=entry_id)
            elif patch.keys() & {"map_x", "map_y"}:
                # Historical input paths continue to use positive village coordinates.
                x, y = after["map_x"], after["map_y"]
                after["map_placement"] = (
                    {"layer": "village", "cell": f"{x - LEGACY_ORIGIN},{y - LEGACY_ORIGIN}"}
                    if x is not None and y is not None
                    else None
                )
        if section == "buildings" and "building_type_id" in patch and before.get("members"):
            code = (
                await operation.connection.execute(
                    sa.select(db.BuildingType.code).where(db.BuildingType.building_type_id == patch["building_type_id"])
                )
            ).scalar_one_or_none()
            if code != "operational" and "members" not in patch:
                patch["members"] = after["members"] = []
        if not exists or section == "treasury":
            validate_patch(section, {key: value for key, value in after.items() if key in FIELDS[section]})
        await self._validate_relations(operation.connection, village, section, entry_id, after, patch, lock=lock)
        if section == "treasury":
            after["budget_ryo"] = village["budget_ryo"] + after["amount_ryo"]
        return before, after, patch, revision, exists

    async def preview_change(self, *, telegram_id, village_id, section, values, expected_revision, entry_id=None):
        """Compute the editable changes without writing village records."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            village = await self._village(operation, village_id, section)
            before, after, _, revision, _ = await self._prepare(
                operation, village, section, entry_id, values, expected_revision
            )
            changes = {
                key: {"before": before.get(key), "after": value}
                for key, value in after.items()
                if before.get(key) != value
            }
            return {"before": before, "after": after, "changes": changes, "revision": revision}

    async def _apply(self, operation, village, section, entry_id, after, patch, exists):
        """Apply an authorized, validated edit using the appropriate table or ledger."""
        connection, village_id = operation.connection, village["village_id"]
        if section == "treasury":
            await connection.execute(
                sa.insert(db.VillageBudgetTransaction).values(
                    village_id=village_id,
                    amount_ryo=after["amount_ryo"],
                    balance_before_ryo=village["budget_ryo"],
                    balance_after_ryo=after["budget_ryo"],
                    category="admin_adjustment",
                    description=after["description"],
                    created_by=operation.actor.user_id,
                )
            )
            # PostgreSQL applies the balance inside the immutable ledger's insert trigger.
            if connection.dialect.name != "postgresql":
                await connection.execute(
                    sa.update(db.Village)
                    .where(db.Village.village_id == village_id)
                    .values(budget_ryo=after["budget_ryo"])
                )
            return village_id
        if section == "awareness":
            target_id = after["target_village_id"]
            # A missing pair is serialized by the locked source village, including new-pair retries.
            predicate = sa.and_(
                db.VillageAwareness.source_village_id == village_id, db.VillageAwareness.target_village_id == target_id
            )
            stored = (
                await connection.execute(sa.select(db.VillageAwareness.target_village_id).where(predicate))
            ).scalar_one_or_none()
            if stored is None:
                await connection.execute(
                    sa.insert(db.VillageAwareness).values(
                        source_village_id=village_id, target_village_id=target_id, value=after["value"]
                    )
                )
            else:
                if entry_id is None:
                    raise ConflictError(
                        copy_text("villages.administration.VillageAdministrationService._validate_relations.text_01")
                    )
                await connection.execute(
                    sa.update(db.VillageAwareness)
                    .where(predicate)
                    .values(value=after["value"], updated_at=datetime.now(timezone.utc))
                )
            return target_id
        effective_id = village_id if section == "profile" else entry_id
        model, key, predicate = self._target(section, village_id, effective_id)
        if patch.get("delete"):
            if section in _MEMBERS:
                member_model, member_key = _MEMBERS[section]
                await connection.execute(
                    sa.delete(member_model).where(getattr(member_model, member_key) == effective_id)
                )
            await connection.execute(sa.delete(model).where(predicate))
            return effective_id
        writable = {
            field: value
            for field, value in (patch if exists else after).items()
            if field not in {"members", "delete", "map_placement"}
        }
        if exists:
            if writable:
                if "updated_at" in model.__table__.c:
                    writable["updated_at"] = datetime.now(timezone.utc)
                await connection.execute(sa.update(model).where(predicate).values(**writable))
        else:
            writable["village_id"] = village_id
            if section in {"documents", "organizations"}:
                writable["import_key"] = "native:" + uuid4().hex
                if section == "organizations":
                    writable["kind"] = "organization"
            effective_id = (
                await connection.execute(sa.insert(model).values(**writable).returning(getattr(model, key)))
            ).scalar_one()
        if "members" in patch:
            member_model, member_key = _MEMBERS[section]
            await connection.execute(sa.delete(member_model).where(getattr(member_model, member_key) == effective_id))
            if after["members"]:
                await connection.execute(
                    sa.insert(member_model), [{member_key: effective_id, **member} for member in after["members"]]
                )
        if section == "buildings":
            if "map_placement" in patch:
                await write_placement(connection, village, effective_id, after["map_placement"])
            elif patch.keys() & {"map_x", "map_y"}:
                placement = db.AtlasBuildingPlacement
                await connection.execute(sa.delete(placement).where(placement.building_id == effective_id))
        return effective_id

    async def save_change(
        self, *, telegram_id, village_id, section, values, expected_revision, submission_key, reason=None, entry_id=None
    ):
        """Lock the scope, verify the revision and save one idempotent edit with audit evidence."""
        submission_key = text(submission_key, "submission_key", 96, required=True)
        reason = text(reason, "reason", 2000)
        if section == "treasury" and not (reason and reason.strip()):
            invalid("Укажите причину изменения казны.")
        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            village = await self._village(operation, village_id, section, lock=True)
            values = validate_patch(section, values)
            request_digest = digest(
                {"village_id": village_id, "section": section, "entry_id": entry_id, "values": values, "reason": reason}
            )
            previous = (
                (
                    await operation.connection.execute(
                        sa.select(db.VillageChange.request_digest, db.VillageChange.result).where(
                            db.VillageChange.actor_user_id == operation.actor.user_id,
                            db.VillageChange.submission_key == submission_key,
                        )
                    )
                )
                .mappings()
                .one_or_none()
            )
            if previous is not None:
                if previous["request_digest"] != request_digest:
                    raise ConflictError(
                        copy_text("villages.administration.VillageAdministrationService.save_change.text_01")
                    )
                return previous["result"]
            before, after, patch, _, exists = await self._prepare(
                operation, village, section, entry_id, values, expected_revision, lock=True
            )
            effective_id = await self._apply(operation, village, section, entry_id, after, patch, exists)
            await operation.connection.execute(
                sa.update(db.Village)
                .where(db.Village.village_id == village_id)
                .values(updated_at=datetime.now(timezone.utc))
            )
            village = await self._village(operation, village_id, section)
            result_id = entry_id if section in {"profile", "treasury"} else effective_id
            if patch.get("delete"):
                result = {
                    "section": section,
                    "entry_id": effective_id,
                    "values": {"delete": True},
                    "revision": self._revision(village, section, effective_id, {"delete": True}),
                }
            else:
                result = await self._editor(operation.connection, village, section, result_id)
            await operation.connection.execute(
                sa.insert(db.VillageChange).values(
                    actor_user_id=operation.actor.user_id,
                    village_id=village_id,
                    section=section,
                    entry_id=effective_id,
                    before=before if exists else None,
                    after=after,
                    submission_key=submission_key,
                    request_digest=request_digest,
                    result=result,
                    reason=reason,
                )
            )
            if section == "teams":
                await _notify_team_roster(operation.connection, before, after)
            return result

    @staticmethod
    async def _page(connection, query, cursor, limit):
        """Fetch one bounded page, retaining a lookahead row for the next cursor."""
        integer(cursor, "cursor", maximum=2**31 - 1)
        integer(limit, "limit", minimum=1, maximum=50)
        rows = list(
            (
                await connection.execute(
                    query.order_by(query.selected_columns.name, query.selected_columns.id)
                    .offset(cursor)
                    .limit(limit + 1)
                )
            ).mappings()
        )
        more = len(rows) > limit
        return {
            "items": [dict(row) for row in rows[:limit]],
            "has_more": more,
            "next_cursor": cursor + limit if more else None,
        }

    async def list_entries(self, *, telegram_id, village_id, section, cursor=0, limit=8, search=""):
        """Return a page of editable records within the administrator's village scope."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            await self._village(operation, village_id, section)
            if section in {"profile", "treasury"}:
                query = sa.select(db.Village.village_id.label("id"), db.Village.name).where(
                    db.Village.village_id == village_id
                )
            elif section == "awareness":
                query = sa.select(db.Village.village_id.label("id"), db.Village.name).where(
                    db.Village.village_id != village_id, db.Village.code != "suna", db.Village.status == "active"
                )
            else:
                model, primary_key = _TARGETS[section]
                name = model.title if section in {"documents", "organizations"} else model.name
                query = sa.select(getattr(model, primary_key).label("id"), name.label("name")).where(
                    model.village_id == village_id
                )
                if section in {"documents", "organizations"}:
                    query = query.where(
                        model.kind == "organization" if section == "organizations" else model.kind != "organization"
                    )
            if search.strip():
                query = query.where(query.selected_columns.name.icontains(search.strip(), autoescape=True))
            return await self._page(operation.connection, query, cursor, limit)

    async def list_choices(self, *, telegram_id, village_id, kind, cursor=0, limit=8):
        """Return authorized reference choices for the selected village editor field."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            await self._village(operation, village_id, "profile")
            if kind == "character":
                query = sa.select(db.Character.character_id.label("id"), db.Character.name).where(
                    db.Character.village_id == village_id, db.Character.status == "active"
                )
            elif kind == "building_type":
                await self._village(operation, village_id, "buildings")
                query = sa.select(
                    db.BuildingType.building_type_id.label("id"), db.BuildingType.name, db.BuildingType.code
                ).where(db.BuildingType.code != "complex")
            elif kind == "village":
                await self._village(operation, village_id, "awareness")
                query = sa.select(db.Village.village_id.label("id"), db.Village.name).where(
                    db.Village.village_id != village_id, db.Village.code != "suna", db.Village.status == "active"
                )
            else:
                invalid("Неизвестный список выбора.")
            return await self._page(operation.connection, query, cursor, limit)
