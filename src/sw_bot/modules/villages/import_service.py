"""Apply a validated village source once, with an explicit database snapshot."""

import hashlib
import json
from datetime import datetime, timezone

import sqlalchemy as sa

from sw_bot.application.ports.documents import DocumentIntegrityError
from sw_bot.database import models as db
from sw_bot.modules.villages.building_text import split_building_text
from sw_bot.modules.villages.import_contract import bundle_digest, validate_bundle
from sw_bot.shared.errors.common import AccessDeniedError


class VillageImportConflict(ValueError):
    """The reviewed target or its existing definitions require reconsideration."""


def _fingerprint(value):
    """Hash canonical import data or plan evidence for repeatable comparisons."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def _require_superadmin(actor):
    """Restrict village import preparation and application to global administrators."""
    if not actor.is_superadmin:
        raise AccessDeniedError(actor.user_id, "village_import")


class VillageImportService:
    """Preview and apply explicit village imports while detecting conflicts and retries."""

    def __init__(self, operations, documents):
        """Bind import transactions and the archived source document store."""
        self._operations = operations
        self._documents = documents

    async def preview(self, *, telegram_id, bundle, member_bindings=None):
        """Validate the source and return a scoped plan with conflicts and current revision."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            _require_superadmin(operation.actor)
            bundle = validate_bundle(bundle)
            bindings = self._bindings(bundle, member_bindings)
            return await self._plan(operation.connection, bundle, bindings)

    async def apply(self, *, telegram_id, bundle, expected_state, member_bindings=None):
        # The first transaction authenticates and validates before external I/O.
        """Check the expected plan and write the authorized village import atomically."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            _require_superadmin(operation.actor)
            bundle = validate_bundle(bundle)
            bindings = self._bindings(bundle, member_bindings)
            plan = await self._plan(operation.connection, bundle, bindings)
            if plan["already_applied"]:
                return plan
            self._check_plan(plan, expected_state)

        content = bundle["source_json"].encode("utf-8")
        key = hashlib.sha256(("village-source:" + bundle["source_sha256"]).encode()).hexdigest()[:32]
        stored = await self._documents.put(content, bundle["source_file_name"], storage_key=key)
        if stored.sha256 != bundle["source_sha256"] or stored.storage_key != key or stored.byte_size != len(content):
            raise DocumentIntegrityError()

        async with self._operations.by_telegram_id(telegram_id, lock_user=True) as operation:
            _require_superadmin(operation.actor)
            plan = await self._plan(operation.connection, bundle, bindings, lock=True)
            if plan["already_applied"]:
                return plan
            self._check_plan(plan, expected_state)
            await self._write(operation.connection, operation.actor, bundle, bindings, plan, stored)
            return {**plan, "applied": True, "already_applied": False}

    @staticmethod
    def _bindings(bundle, bindings):
        """Validate explicit links between source names and existing characters or villages."""
        bindings = {} if bindings is None else dict(bindings)
        names = {name for team in bundle["teams"] for name in team["members"]}
        if any(
            name not in names
            or not isinstance(character_id, int)
            or isinstance(character_id, bool)
            or character_id <= 0
            for name, character_id in bindings.items()
        ):
            raise VillageImportConflict("Bindings must name source members and existing character IDs.")
        if len(set(bindings.values())) != len(bindings):
            raise VillageImportConflict("A character cannot represent several source names.")
        return bindings

    @staticmethod
    def _check_plan(plan, expected_state):
        """Reject an outdated or conflicting import plan before writing records."""
        if plan["conflicts"]:
            raise VillageImportConflict(
                "Existing village data conflicts with this import: " + "; ".join(plan["conflicts"])
            )
        if not isinstance(expected_state, str) or expected_state != plan["expected_state"]:
            raise VillageImportConflict("Village state changed or no reviewed expected_state was supplied.")

    async def _plan(self, connection, bundle, bindings, *, lock=False):  # pylint: disable=too-many-locals
        """Compare imported records with the current village and compute a preview."""
        query = sa.select(db.Village).where(db.Village.code == bundle["profile"]["code"])
        if lock:
            query = query.with_for_update()
        village = (await connection.execute(query)).mappings().one_or_none()
        if village is None:
            raise VillageImportConflict("Target village does not exist.")
        village = dict(village)
        village_id = village["village_id"]
        digest = bundle_digest(bundle, bindings)
        counts = {
            key: len(bundle[key]) for key in ("buildings", "teams", "documents", "awareness", "mission_statistics")
        }
        counts["named_buildings"] = len(bundle["buildings"])
        counts["bound_members"] = len(bindings)
        base = {
            "village_id": village_id,
            "bundle_digest": digest,
            "counts": counts,
            "warnings": bundle["warnings"],
            "applied": False,
        }
        if village["import_digest"] == digest:
            return {
                **base,
                "expected_state": _fingerprint({"digest": digest, "village_id": village_id}),
                "conflicts": [],
                "already_applied": True,
            }

        tables = {
            "buildings": (db.VillageBuilding, db.VillageBuilding.village_id == village_id),
            "teams": (db.Team, db.Team.village_id == village_id),
            "documents": (db.VillageDocument, db.VillageDocument.village_id == village_id),
            "awareness": (db.VillageAwareness, db.VillageAwareness.source_village_id == village_id),
            "statistics": (db.VillageMissionStatistic, db.VillageMissionStatistic.village_id == village_id),
            "ledger": (db.VillageBudgetTransaction, db.VillageBudgetTransaction.village_id == village_id),
        }
        state = {"village": village}
        for name, (table, predicate) in tables.items():
            snapshot_query = sa.select(table).where(predicate)
            if lock:
                snapshot_query = snapshot_query.order_by(*table.__table__.primary_key.columns).with_for_update()
            rows = (await connection.execute(snapshot_query)).mappings().all()
            state[name] = sorted(
                (dict(row) for row in rows), key=lambda row: json.dumps(row, sort_keys=True, default=str)
            )
        team_ids = [row["team_id"] for row in state["teams"]]
        state["members"] = [
            dict(row)
            for row in (
                await connection.execute(sa.select(db.TeamMember).where(db.TeamMember.team_id.in_(team_ids)))
            ).mappings()
        ]
        state["members"].sort(key=lambda row: (row["team_id"], row["character_id"]))
        types = (await connection.execute(sa.select(db.BuildingType))).mappings().all()
        state["types"] = sorted((dict(row) for row in types), key=lambda row: row["building_type_id"])
        codes = [entry["target_code"] for entry in bundle["awareness"]]
        targets = (
            (
                await connection.execute(
                    sa.select(db.Village.village_id, db.Village.code).where(db.Village.code.in_(codes))
                )
            )
            .mappings()
            .all()
        )
        state["targets"] = sorted((dict(row) for row in targets), key=lambda row: row["code"])
        # Resolve all same-name candidates, never a fuzzy/automatic source-to-account mapping.
        character_query = sa.select(
            db.Character.character_id, db.Character.name, db.Character.status, db.Character.village_id
        ).where(sa.or_(db.Character.character_id.in_(bindings.values()), db.Character.name.in_(bindings.keys())))
        if lock:
            character_query = character_query.order_by(db.Character.character_id).with_for_update()
        characters = (await connection.execute(character_query)).mappings().all()
        state["characters"] = sorted((dict(row) for row in characters), key=lambda row: row["character_id"])
        conflicts = self._conflicts(state, bundle, bindings)
        return {
            **base,
            "expected_state": _fingerprint({"digest": digest, "state": state}),
            "conflicts": conflicts,
            "already_applied": False,
        }

    @staticmethod
    def _conflicts(state, bundle, bindings):  # pylint: disable=too-many-locals,too-many-branches
        """Collect name and identity conflicts requiring resolution before import."""
        conflicts = []
        village = state["village"]
        if village["import_digest"] is not None:
            conflicts.append("a different source bundle was already imported")
        for field in ("leader_name", "base_farms", "base_mines"):
            if village[field] is not None and village[field] != bundle["profile"][field]:
                conflicts.append("profile " + field)
        if village["budget_ryo"] not in (0, bundle["profile"]["budget_ryo"]):
            conflicts.append("budget balance")
        if village["source_storage_key"] or village["source_sha256"] or village["imported_at"]:
            conflicts.append("existing source metadata")
        type_codes = {row["code"] for row in state["types"]}
        if any(entry["building_type_code"] not in type_codes for entry in bundle["buildings"]):
            conflicts.append("missing building types")
        targets = {row["code"]: row["village_id"] for row in state["targets"]}
        if any(item["target_code"] not in targets for item in bundle["awareness"]):
            conflicts.append("missing awareness targets")
        desired_awareness = {targets.get(item["target_code"]): item["value"] for item in bundle["awareness"]}
        for row in state["awareness"]:
            if row["value"] and row["value"] != desired_awareness.get(row["target_village_id"]):
                conflicts.append("awareness " + str(row["target_village_id"]))
        statistics = {
            item["rank"]: (item["success_count"], item["failure_count"]) for item in bundle["mission_statistics"]
        }
        for row in state["statistics"]:
            current = row["success_count"], row["failure_count"]
            if current != (0, 0) and current != statistics.get(row["mission_rank"]):
                conflicts.append("mission statistics " + row["mission_rank"])
        # An import never adopts an existing definition on the strength of its name.
        for section in ("buildings", "teams", "documents"):
            if state[section]:
                conflicts.append("existing " + section + " require explicit reconciliation")
        for name, character_id in bindings.items():
            matches = [
                row
                for row in state["characters"]
                if row["name"] == name and row["status"] == "active" and row["village_id"] == village["village_id"]
            ]
            if len(matches) != 1 or matches[0]["character_id"] != character_id:
                conflicts.append("invalid or ambiguous member binding: " + name)
        return conflicts

    @staticmethod
    async def _write(  # pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-locals,too-many-branches
        connection, actor, bundle, bindings, plan, stored
    ):
        """Apply the validated village snapshot and its imported relationships."""
        village_id = plan["village_id"]
        now = datetime.now(timezone.utc)
        village = (
            (await connection.execute(sa.select(db.Village).where(db.Village.village_id == village_id)))
            .mappings()
            .one()
        )
        if village["budget_ryo"] == 0 and bundle["profile"]["budget_ryo"]:
            await connection.execute(
                sa.insert(db.VillageBudgetTransaction).values(
                    village_id=village_id,
                    amount_ryo=bundle["profile"]["budget_ryo"],
                    balance_before_ryo=0,
                    balance_after_ryo=bundle["profile"]["budget_ryo"],
                    category="opening_balance",
                    description="Начальный остаток по подтверждённому источнику деревни",
                    created_by=actor.user_id,
                )
            )
        values = {key: bundle["profile"][key] for key in ("leader_name", "base_farms", "base_mines")}
        values.update(
            budget_enabled=True,
            buildings_enabled=True,
            budget_confirmed_at=now,
            source_storage_key=stored.storage_key,
            source_sha256=stored.sha256,
            import_digest=plan["bundle_digest"],
            imported_at=now,
        )
        await connection.execute(sa.update(db.Village).where(db.Village.village_id == village_id).values(**values))
        target_ids = dict((await connection.execute(sa.select(db.Village.code, db.Village.village_id))).all())
        for item in bundle["awareness"]:
            predicate = sa.and_(
                db.VillageAwareness.source_village_id == village_id,
                db.VillageAwareness.target_village_id == target_ids[item["target_code"]],
            )
            result = await connection.execute(
                sa.update(db.VillageAwareness).where(predicate).values(value=item["value"])
            )
            if not result.rowcount:
                await connection.execute(
                    sa.insert(db.VillageAwareness).values(
                        source_village_id=village_id,
                        target_village_id=target_ids[item["target_code"]],
                        value=item["value"],
                    )
                )
        for item in bundle["mission_statistics"]:
            values = {"success_count": item["success_count"], "failure_count": item["failure_count"]}
            result = await connection.execute(
                sa.update(db.VillageMissionStatistic)
                .where(
                    db.VillageMissionStatistic.village_id == village_id,
                    db.VillageMissionStatistic.mission_rank == item["rank"],
                )
                .values(**values)
            )
            if not result.rowcount:
                await connection.execute(
                    sa.insert(db.VillageMissionStatistic).values(
                        village_id=village_id, mission_rank=item["rank"], **values
                    )
                )
        type_ids = dict(
            (await connection.execute(sa.select(db.BuildingType.code, db.BuildingType.building_type_id))).all()
        )
        for item in bundle["buildings"]:
            description, effect = split_building_text(item["description"], import_key=item["import_key"])
            kind = "other" if item["building_type_code"] == "complex" else item["building_type_code"]
            await connection.execute(
                sa.insert(db.VillageBuilding).values(
                    village_id=village_id,
                    building_type_id=type_ids[kind],
                    name=item["name"],
                    description=description,
                    effect=effect,
                    source_url=item["source_url"],
                    import_key=item["import_key"],
                    status="active",
                )
            )
        for item in bundle["teams"]:
            body = item["description"]
            missing_members = [name for name in item["members"] if name not in body]
            if missing_members:
                body += "\n\nСостав по источнику:\n" + "\n".join(missing_members)
            team_id = (
                await connection.execute(
                    sa.insert(db.Team)
                    .values(
                        village_id=village_id,
                        name=item["name"],
                        description=body,
                        import_key=item["import_key"],
                        source_url=item["source_url"],
                        status="active",
                    )
                    .returning(db.Team.team_id)
                )
            ).scalar_one()
            for name in item["members"]:
                if name in bindings:
                    await connection.execute(
                        sa.insert(db.TeamMember).values(team_id=team_id, character_id=bindings[name])
                    )
        for item in bundle["documents"]:
            await connection.execute(sa.insert(db.VillageDocument).values(village_id=village_id, **item))
