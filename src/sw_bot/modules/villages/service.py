"""Village projections keep administrative information behind an explicit policy."""

import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, Literal

from sqlalchemy import select

from sw_bot.application.operations import OperationFactory
from sw_bot.application.policies import require_village_admin
from sw_bot.database import models as db
from sw_bot.modules.characters.queries import CharacterReadService
from sw_bot.modules.villages.queries import (
    building_type_order,
    building_types_query,
    entry_query,
    member_query,
    public_data,
    section_query,
)
from sw_bot.shared.errors.common import AccessDeniedError, EntityNotFoundById

VillageViewMode = Literal["player", "admin"]


@dataclass(frozen=True)
class VillageView:
    """Carry the village identity and a projection scoped to the requesting actor."""

    village_id: int
    name: str
    data: dict[str, Any]


class VillageService:
    """Read village cards, sections and entries through current membership and administrator policy."""

    def __init__(self, operations: OperationFactory):
        """Bind village reads to authenticated database operations."""
        self._operations = operations

    async def get_my_village(self, *, telegram_id: int) -> VillageView | None:
        """Return the public card of the actor's active character village when assigned."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            village_id = (
                await operation.connection.execute(
                    select(db.Character.village_id).where(
                        db.Character.user_id == operation.actor.user_id, db.Character.status == "active"
                    )
                )
            ).scalar_one_or_none()
        return (
            await self.get_public_card(telegram_id=telegram_id, village_id=village_id)
            if village_id is not None
            else None
        )

    async def get_public_card(self, *, telegram_id: int, village_id: int) -> VillageView:
        """Return the player-facing village card for a member or authorized administrator."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            await self._require_member(operation, village_id)
            row = await self._village(operation, village_id)
            return VillageView(row["village_id"], row["name"], await public_data(operation.connection, row))

    @staticmethod
    def _is_admin(actor, village_id: int) -> bool:
        """Determine whether the actor may administer the selected village."""
        return actor.is_superadmin or village_id in actor.admin_village_ids

    @classmethod
    async def _require_member(cls, operation, village_id: int) -> None:
        """Require active membership unless the actor administers the selected village."""
        if cls._is_admin(operation.actor, village_id):
            return
        own_village = (
            await operation.connection.execute(
                select(db.Character.village_id).where(
                    db.Character.user_id == operation.actor.user_id, db.Character.status == "active"
                )
            )
        ).scalar_one_or_none()
        if own_village != village_id:
            raise AccessDeniedError(village_id, "village")

    @classmethod
    async def _administrative_projection(cls, operation, village_id: int, view: VillageViewMode | None) -> bool:
        """Check village scope before choosing the fields available in the requested view."""
        if view == "admin":
            require_village_admin(operation.actor, village_id)
            return True
        await cls._require_member(operation, village_id)
        return view is None and cls._is_admin(operation.actor, village_id)

    @staticmethod
    async def _village(operation, village_id: int) -> dict:
        """Load a village record by identifier or raise the public missing-record error."""
        row = (
            (await operation.connection.execute(select(db.Village).where(db.Village.village_id == village_id)))
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise EntityNotFoundById(village_id, "village")
        return dict(row)

    async def get_section(
        self,
        *,
        telegram_id: int,
        village_id: int,
        section: str,
        cursor: int = 0,
        limit: int = 8,
        building_type_id: int | None = None,
        search: str = "",
        view: VillageViewMode | None = None,
    ) -> dict:
        # pylint: disable=too-many-arguments,too-many-locals
        """Read a visible section page and add section-specific navigation or totals."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            private = await self._administrative_projection(operation, village_id, view)
            village = await self._village(operation, village_id)
            if not private and section not in {"shinobi", "buildings", "documents", "map"}:
                raise AccessDeniedError(village_id, "village")
            if (
                section == "treasury"
                and not village["budget_enabled"]
                or section == "buildings"
                and not village["buildings_enabled"]
            ):
                raise AccessDeniedError(village_id, section)
            query = section_query(section, village_id, private=private, building_type_id=building_type_id)
            if section == "buildings" and search.strip():
                query = query.where(query.selected_columns.name.icontains(search.strip(), autoescape=True))
            if section == "map" and not village["buildings_enabled"]:
                query = query.where(False)
            if section == "awareness" and village["code"] == "suna":
                query = query.where(False)
            cursor, limit = max(0, cursor), min(50, max(1, limit))
            ordering = (query.selected_columns.name, query.selected_columns.kind, query.selected_columns.id)
            if section == "treasury":
                ordering = (query.selected_columns.created_at.desc(), query.selected_columns.id.desc())
            elif section == "buildings":
                ordering = (building_type_order(query.selected_columns.building_type_code), *ordering)
            rows = list(
                (
                    await operation.connection.execute(query.order_by(*ordering).offset(cursor).limit(limit + 1))
                ).mappings()
            )
            has_more = len(rows) > limit
            result = {
                "items": [dict(row) for row in rows[:limit]],
                "has_more": has_more,
                "next_cursor": cursor + limit if has_more else None,
            }
            if section == "shinobi":
                for item in result["items"]:
                    username = item.pop("username", None)
                    telegram_user_id = item.pop("telegram_id")
                    protected = item.pop("protected_owner")
                    item["profile_url"] = (
                        f"https://t.me/{username}"
                        if username and re.fullmatch(r"[A-Za-z0-9_]{5,32}", username)
                        else f"tg://user?id={telegram_user_id}"
                    )
                    item["can_open_dossier"] = private and (operation.actor.is_superadmin or not protected)
            if section == "map":
                result["visibility"] = "public"
                if private:
                    result["visibility"] = "superadmin" if operation.actor.is_superadmin else "administrative"
            if section == "treasury":
                result["budget_ryo"] = village["budget_ryo"] if village["budget_confirmed_at"] is not None else None
                result["budget_confirmed_at"] = village["budget_confirmed_at"]
            return result

    # pylint: disable-next=too-many-arguments
    async def get_building_types(
        self, *, telegram_id: int, village_id: int, cursor: int = 0, limit: int = 8, view: VillageViewMode | None = None
    ) -> dict:
        """Return the categories of buildings visible to the requesting actor."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            private = await self._administrative_projection(operation, village_id, view)
            village = await self._village(operation, village_id)
            if not village["buildings_enabled"]:
                raise AccessDeniedError(village_id, "buildings")
            cursor, limit = max(0, cursor), min(50, max(1, limit))
            query = building_types_query(village_id, private=private)
            rows = list(
                (
                    await operation.connection.execute(
                        query.order_by(
                            building_type_order(db.BuildingType.code),
                            db.BuildingType.name,
                            db.BuildingType.building_type_id,
                        )
                        .offset(cursor)
                        .limit(limit + 1)
                    )
                ).mappings()
            )
            has_more = len(rows) > limit
            return {
                "items": [dict(row) for row in rows[:limit]],
                "has_more": has_more,
                "next_cursor": cursor + limit if has_more else None,
            }

    # pylint: disable-next=too-many-arguments
    async def get_entry(
        self, *, telegram_id: int, village_id: int, section: str, entry_id: int, view: VillageViewMode | None = None
    ) -> dict:
        """Return one visible village record, including authorized roster details where applicable."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            private = await self._administrative_projection(operation, village_id, view)
            village = await self._village(operation, village_id)
            if not private and section not in {"buildings", "documents"}:
                raise AccessDeniedError(village_id, "village")
            if section == "buildings" and not village["buildings_enabled"]:
                raise AccessDeniedError(village_id, section)
            query = entry_query(section, village_id, entry_id, private=private)
            row = (await operation.connection.execute(query)).mappings().one_or_none()
            if row is None:
                raise EntityNotFoundById(entry_id, section)
            result = dict(row)
            if section == "buildings":
                result.update(
                    village_name=village["name"],
                    administrative=private,
                    can_admin=self._is_admin(operation.actor, village_id),
                )
                if not private:
                    result.pop("map_x")
                    result.pop("map_y")
            if section in {"teams", "organizations"} or (
                section == "buildings" and result["building_type_code"] == "operational"
            ):
                result["members"] = [
                    dict(member)
                    for member in (
                        await operation.connection.execute(member_query(section, village_id, entry_id))
                    ).mappings()
                ]
            return result

    async def get_source(self, *, telegram_id: int, village_id: int) -> dict:
        """Return archived import metadata to an administrator authorized for this village."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            require_village_admin(operation.actor, village_id)
            village = await self._village(operation, village_id)
            key, sha256 = village["source_storage_key"], village["source_sha256"]
            if not key or not sha256:
                raise EntityNotFoundById(village_id, "village_source")
            file_name = PurePosixPath(key).name
            if not file_name.endswith(".json"):
                file_name = f"{village['code']}-source.json"
            return {"storage_key": key, "sha256": sha256, "file_name": file_name}

    async def get_export_data(self, *, telegram_id: int, village_id: int) -> dict:
        """Authorize the full village export independently of Telegram navigation."""
        from .snapshot import village_snapshot  # pylint: disable=import-outside-toplevel

        async with self._operations.by_telegram_id(telegram_id) as operation:
            require_village_admin(operation.actor, village_id)
            return await village_snapshot(
                operation.connection, operation.actor, await self._village(operation, village_id)
            )

    async def get_admin_details(self, *, telegram_id: int, village_id: int) -> VillageView:
        """Return administrative village details, including confirmed treasury and awareness data."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            require_village_admin(operation.actor, village_id)
            row = (
                (await operation.connection.execute(select(db.Village).where(db.Village.village_id == village_id)))
                .mappings()
                .one_or_none()
            )
            if row is None:
                raise EntityNotFoundById(village_id, "village")
            data = dict(row)
            data.update(await public_data(operation.connection, data, private=True))
            if data["budget_confirmed_at"] is None or not data["budget_enabled"]:
                data["budget_ryo"] = None
            for key, model, predicate in (
                ("buildings", db.VillageBuilding, db.VillageBuilding.village_id == village_id),
                ("mission_statistics", db.VillageMissionStatistic, db.VillageMissionStatistic.village_id == village_id),
                (
                    "budget_transactions",
                    db.VillageBudgetTransaction,
                    db.VillageBudgetTransaction.village_id == village_id,
                ),
            ):
                data[key] = [
                    dict(item)
                    for item in (
                        await operation.connection.execute(select(model).where(predicate).limit(20))
                    ).mappings()
                ]
                if key == "buildings":
                    for building in data[key]:
                        building.pop("parent_building_id", None)
                        building.pop("is_complex", None)
            data["awareness"] = []
            if row["code"] != "suna":
                targets = db.Village.__table__.alias("awareness_target")
                awareness = select(db.VillageAwareness, targets.c.name.label("target_name")).join(
                    targets, targets.c.village_id == db.VillageAwareness.target_village_id
                )
                data["awareness"] = [
                    dict(item)
                    for item in (
                        await operation.connection.execute(
                            awareness.where(
                                db.VillageAwareness.source_village_id == village_id, targets.c.code != "suna"
                            ).order_by(targets.c.name, targets.c.village_id)
                        )
                    ).mappings()
                ]
            return VillageView(row["village_id"], row["name"], data)

    async def list_characters(self, *, telegram_id: int, village_id: int, cursor: int = 0):
        """Delegate the village roster to character visibility rules after checking administrator scope."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            require_village_admin(operation.actor, village_id)
        return await CharacterReadService(self._operations).list_visible(
            telegram_id=telegram_id, village_id=village_id, cursor=cursor
        )
