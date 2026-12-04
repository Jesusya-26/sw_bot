"""Authorization and transactional village import behavior on disposable PostgreSQL."""

import hashlib
import os
import unittest
from contextlib import asynccontextmanager
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch

import sqlalchemy as sa

from sw_bot.application.identity import Actor
from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.modules.villages.import_service import VillageImportConflict, VillageImportService
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business.documents import MemoryDocumentStore
from tests.business.storage import SqlManager


class DeniedOperations:
    @asynccontextmanager
    async def by_telegram_id(self, telegram_id, **kwargs):
        yield SimpleNamespace(actor=Actor(1, False, False, frozenset({1})), connection=None)


class ImportAuthorizationTests(unittest.IsolatedAsyncioTestCase):
    async def test_non_superadmin_cannot_preview_source_or_write_storage(self):
        from sw_bot.modules.villages.import_service import VillageImportService

        service = VillageImportService(DeniedOperations(), None)
        with self.assertRaises(AccessDeniedError):
            await service.preview(telegram_id=12, bundle={})
        with self.assertRaises(AccessDeniedError):
            await service.apply(telegram_id=12, bundle={}, expected_state="old")


class ImportCliTests(unittest.TestCase):
    def test_apply_requires_saved_plan_before_accessing_runtime(self):
        from sw_bot.interfaces.cli.villages import main

        with self.assertRaises(SystemExit) as raised:
            main(["--telegram-id", "1", "--source", "missing.zip", "--apply"])
        self.assertEqual(raised.exception.code, 2)

    def test_cli_never_prints_configuration_exception(self):
        from sw_bot.interfaces.cli.villages import main

        with (
            patch("sw_bot.interfaces.cli.villages.prepare_konoha", side_effect=ValueError("SECRET-CREDENTIAL")),
            patch("sys.stderr", new_callable=StringIO) as stderr,
        ):
            with self.assertRaises(SystemExit) as raised:
                main(["--telegram-id", "1", "--source", "missing.zip"])
        self.assertEqual(raised.exception.code, 1)
        self.assertNotIn("SECRET-CREDENTIAL", stderr.getvalue())


def sample_bundle():
    raw = '{"messages": []}'
    return {
        "schema_version": 1,
        "source_json": raw,
        "source_sha256": hashlib.sha256(raw.encode()).hexdigest(),
        "source_file_name": "result.json",
        "profile": {
            "code": "konoha",
            "leader_name": "Фугаку Учиха",
            "base_farms": 7,
            "base_mines": 5,
            "budget_ryo": 73525,
        },
        "awareness": [{"target_code": "iwa", "value": 9}, {"target_code": "shiga", "value": 0}],
        "mission_statistics": [{"rank": "D", "success_count": 29, "failure_count": 0}],
        "buildings": [
            {
                "import_key": "farm",
                "name": "Named farm",
                "building_type_code": "farm",
                "description": "Complete prose",
                "source_url": "https://example.org/farm",
                "parent_key": "tree",
                "is_complex": False,
            },
            {
                "import_key": "tree",
                "name": "Tree",
                "building_type_code": "complex",
                "description": "Complex prose",
                "source_url": None,
                "parent_key": None,
                "is_complex": True,
            },
        ],
        "teams": [
            {
                "import_key": "team",
                "name": "Team one",
                "description": "Complete team prose",
                "source_url": None,
                "members": ["Full Name", "Unbound Name"],
            }
        ],
        "documents": [
            {
                "import_key": "org",
                "title": "Organization",
                "kind": "organization",
                "body": "Full roster",
                "source_url": None,
                "is_private": False,
            }
        ],
        "warnings": ["Keep unbound names as source text"],
    }


class TrackingManager(SqlManager):
    active = 0

    @asynccontextmanager
    async def transaction(self):
        self.active += 1
        try:
            async with super().transaction() as connection:
                yield connection
        finally:
            self.active -= 1


class BoundaryStore(MemoryDocumentStore):
    def __init__(self, manager):
        super().__init__()
        self.manager = manager
        self.after_put = None

    async def put(self, *args, **kwargs):
        if self.manager.active:
            raise AssertionError("Object storage must be outside database transactions")
        result = await super().put(*args, **kwargs)
        if self.after_put:
            self.after_put()
        return result


class VillageImportSqlTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = TrackingManager()
        self.addCleanup(self.manager.engine.dispose)
        self.documents = BoundaryStore(self.manager)
        self.service = VillageImportService(OperationFactory(self.manager), self.documents)
        self.bundle = sample_bundle()
        with self.manager.engine.begin() as c:
            c.execute(sa.insert(db.TelegramUser).values(user_id=1, telegram_id=101, is_superadmin=True))
            c.execute(sa.insert(db.TelegramUser).values(user_id=2, telegram_id=102))
            c.execute(
                sa.insert(db.Village),
                [
                    {"village_id": 1, "code": "konoha", "name": "Коноха"},
                    {"village_id": 2, "code": "iwa", "name": "Ива"},
                    {"village_id": 3, "code": "shiga", "name": "Шига"},
                ],
            )
            c.execute(
                sa.insert(db.BuildingType),
                [
                    {"building_type_id": 1, "code": "farm", "name": "Farm"},
                    {"building_type_id": 2, "code": "complex", "name": "Complex"},
                    {"building_type_id": 3, "code": "other", "name": "Other"},
                ],
            )
            c.execute(
                sa.insert(db.Character).values(
                    character_id=1, user_id=2, name="Full Name", village_id=1, status="active"
                )
            )
            # Mirror the production ledger INSERT trigger for this SQL-only adapter.
            c.exec_driver_sql(
                "CREATE TRIGGER test_budget AFTER INSERT ON village_budget_transactions BEGIN UPDATE villages SET budget_ryo=budget_ryo+NEW.amount_ryo WHERE village_id=NEW.village_id; END"
            )

    async def plan(self, bindings=None):
        return await self.service.preview(telegram_id=101, bundle=self.bundle, member_bindings=bindings)

    async def apply(self, plan=None, bindings=None):
        plan = plan or await self.plan(bindings)
        return await self.service.apply(
            telegram_id=101, bundle=self.bundle, expected_state=plan["expected_state"], member_bindings=bindings
        )

    def rows(self, model):
        with self.manager.engine.connect() as c:
            return [dict(row) for row in c.execute(sa.select(model)).mappings()]

    async def test_apply_once_ledger_source_independent_buildings_and_unbound_text(self):
        plan = await self.plan({"Full Name": 1})
        self.assertEqual([], plan["conflicts"])
        self.assertFalse(self.documents.objects)
        result = await self.apply(plan, {"Full Name": 1})
        self.assertTrue(result["applied"])
        repeated = await self.apply(plan, {"Full Name": 1})
        self.assertTrue(repeated["already_applied"])
        self.assertFalse(repeated["applied"])
        self.assertEqual(1, len(self.documents.objects))
        self.assertEqual(self.bundle["source_json"].encode(), next(iter(self.documents.objects.values())))
        ledger = self.rows(db.VillageBudgetTransaction)
        self.assertEqual(
            [(73525, 0, 73525, "opening_balance")],
            [(r["amount_ryo"], r["balance_before_ryo"], r["balance_after_ryo"], r["category"]) for r in ledger],
        )
        self.assertEqual(73525, self.rows(db.Village)[0]["budget_ryo"])
        buildings = {r["import_key"]: r for r in self.rows(db.VillageBuilding)}
        self.assertIsNone(buildings["farm"]["parent_building_id"])
        self.assertFalse(buildings["tree"]["is_complex"])
        self.assertIn("Unbound Name", self.rows(db.Team)[0]["description"])
        self.assertEqual(1, len(self.rows(db.Character)))
        self.assertEqual(1, len(self.rows(db.TeamMember)))
        self.assertEqual([9, 0], [r["value"] for r in self.rows(db.VillageAwareness)])

    async def test_stale_snapshot_blocks_before_source_storage(self):
        plan = await self.plan()
        with self.manager.engine.begin() as c:
            c.execute(sa.update(db.Village).where(db.Village.village_id == 1).values(description="changed"))
        with self.assertRaises(VillageImportConflict):
            await self.apply(plan)
        self.assertFalse(self.documents.objects)
        self.assertFalse(self.rows(db.Team))

    async def test_source_team_roster_is_not_appended_twice(self):
        description = "Complete team prose\nСостав:\n• Full Name\n• Unbound Name"
        self.bundle["teams"][0]["description"] = description
        await self.apply()
        self.assertEqual(description, self.rows(db.Team)[0]["description"])

    async def test_only_source_members_missing_from_team_prose_are_appended(self):
        self.bundle["teams"][0]["description"] = "Состав:\n• Full Name"
        await self.apply()
        description = self.rows(db.Team)[0]["description"]
        self.assertEqual(1, description.count("Full Name"))
        self.assertEqual(1, description.count("Unbound Name"))

    async def test_race_after_source_storage_rechecks_target_and_preserves_source(self):
        def change():
            with self.manager.engine.begin() as c:
                c.execute(sa.update(db.Village).where(db.Village.village_id == 1).values(description="raced"))

        self.documents.after_put = change
        with self.assertRaises(VillageImportConflict):
            await self.apply()
        self.assertEqual(1, len(self.documents.objects))
        self.assertFalse(self.rows(db.Team))
        self.assertFalse(self.rows(db.VillageBudgetTransaction))

    async def test_source_failure_leaves_database_unmodified(self):
        with patch.object(self.documents, "put", side_effect=OSError("offline")):
            with self.assertRaises(OSError):
                await self.apply()
        self.assertFalse(self.rows(db.VillageBudgetTransaction))
        self.assertIsNone(self.rows(db.Village)[0]["leader_name"])

    async def test_write_failure_rolls_back_profile_ledger_and_all_content(self):
        with self.manager.engine.begin() as c:
            c.exec_driver_sql(
                "CREATE TRIGGER reject_docs BEFORE INSERT ON village_documents BEGIN SELECT RAISE(ABORT, 'test failure'); END"
            )
        with self.assertRaises(sa.exc.DatabaseError):
            await self.apply()
        self.assertFalse(self.rows(db.VillageBudgetTransaction))
        self.assertFalse(self.rows(db.VillageBuilding))
        self.assertFalse(self.rows(db.Team))
        self.assertEqual(0, self.rows(db.Village)[0]["budget_ryo"])
        self.assertIsNone(self.rows(db.Village)[0]["import_digest"])

    async def test_nonmatching_existing_content_budget_and_counters_conflict(self):
        with self.manager.engine.begin() as c:
            c.execute(
                sa.insert(db.VillageBudgetTransaction).values(
                    village_id=1,
                    amount_ryo=1,
                    balance_before_ryo=0,
                    balance_after_ryo=1,
                    category="opening_balance",
                    description="existing",
                )
            )
            c.execute(sa.insert(db.Team).values(village_id=1, name="Team one", description="Other"))
            c.execute(
                sa.insert(db.VillageMissionStatistic).values(
                    village_id=1, mission_rank="D", success_count=1, failure_count=0
                )
            )
        plan = await self.plan()
        self.assertIn("budget balance", plan["conflicts"])
        self.assertIn("mission statistics D", plan["conflicts"])
        self.assertTrue(any("teams" in conflict for conflict in plan["conflicts"]))
        with self.assertRaises(VillageImportConflict):
            await self.apply(plan)
        self.assertFalse(self.documents.objects)

    async def test_foreign_inactive_mismatched_and_ambiguous_bindings_conflict(self):
        for values in ({"village_id": 2}, {"status": "archived"}, {"name": "Other Name"}):
            with self.manager.engine.begin() as c:
                c.execute(sa.update(db.Character).values(name="Full Name", status="active", village_id=1))
                c.execute(sa.update(db.Character).values(**values))
            self.assertTrue((await self.plan({"Full Name": 1}))["conflicts"])
        with self.manager.engine.begin() as c:
            c.execute(sa.update(db.Character).values(name="Full Name", status="active", village_id=1))
            c.execute(sa.insert(db.TelegramUser).values(user_id=3, telegram_id=103))
            c.execute(sa.insert(db.Character).values(user_id=3, name="Full Name", status="active", village_id=1))
        self.assertTrue((await self.plan({"Full Name": 1}))["conflicts"])

    async def test_different_bundle_and_bindings_cannot_overwrite_import(self):
        await self.apply()
        self.bundle["teams"][0]["description"] = "Different source"
        plan = await self.plan()
        self.assertTrue(plan["conflicts"])
        with self.assertRaises(VillageImportConflict):
            await self.apply(plan)


if __name__ == "__main__":
    unittest.main()
