"""Native membership constraints and append-only history on disposable PostgreSQL."""

import asyncio
import importlib
import os
import unittest
from uuid import uuid4

import asyncpg
import sqlalchemy as sa
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from sw_bot.application.errors import ConflictError
from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.modules.villages.administration import VillageAdministrationService

REVISION = "sw_bot.database.migrations.versions.2026-10-21_q06f12555b90_village_management"
DSN = os.environ.get("SW_VILLAGES_TEST_URL")


class _PostgresManager:
    def __init__(self, engine):
        self.engine = engine

    def transaction(self):
        return self.engine.begin()


class VillageManagementSchemaTests(unittest.TestCase):
    def test_memberships_require_real_characters_and_audit_requires_actor_and_idempotency(self):
        for model, key, target in (
            (db.BuildingStaff, "village_building_id", "villages.village_buildings.village_building_id"),
            (db.OrganizationMember, "village_document_id", "villages.village_documents.village_document_id"),
        ):
            self.assertEqual("villages", model.__table__.schema)
            self.assertEqual({key, "character_id"}, {column.name for column in model.__table__.primary_key})
            self.assertEqual(target, next(iter(model.__table__.c[key].foreign_keys)).target_fullname)
            self.assertEqual(
                "shinobi.characters.character_id",
                next(iter(model.__table__.c.character_id.foreign_keys)).target_fullname,
            )
        audit = db.VillageChange.__table__
        self.assertFalse(audit.c.actor_user_id.nullable)
        self.assertTrue(
            any(
                isinstance(constraint, sa.UniqueConstraint)
                and {"actor_user_id", "submission_key"} == {column.name for column in constraint}
                for constraint in audit.constraints
            )
        )

    def test_migration_is_on_current_branch(self):
        revision = importlib.import_module(REVISION)
        self.assertEqual("p95e01444a89", revision.down_revision)


@unittest.skipUnless(DSN, "requires disposable SW_VILLAGES_TEST_URL with database creation privileges")
class VillageManagementPostgresTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(DSN, database="postgres")
        self.name = "sw_native_village_" + uuid4().hex[:12]
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')

    async def asyncTearDown(self):
        await self.admin.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=$1 AND pid<>pg_backend_pid()",
            self.name,
        )
        await self.admin.execute(f'DROP DATABASE IF EXISTS "{self.name}"')
        await self.admin.close()

    async def upgrade(self, revisions):
        engine = create_async_engine(make_url(DSN).set(drivername="postgresql+asyncpg", database=self.name))
        try:
            async with engine.connect() as connection:

                def run(sync):
                    context = MigrationContext.configure(sync)
                    with context.begin_transaction(), Operations.context(context):
                        for revision in revisions:
                            revision.module.upgrade()

                await connection.run_sync(run)
        finally:
            await engine.dispose()

    async def assert_constraints(self, *, existing_team=None):
        connection = await asyncpg.connect(DSN, database=self.name)
        try:
            for model in (db.BuildingStaff, db.OrganizationMember, db.VillageChange):
                columns = await connection.fetch(
                    "SELECT column_name FROM information_schema.columns WHERE table_schema=$1 AND table_name=$2",
                    model.__table__.schema,
                    model.__table__.name,
                )
                self.assertEqual(set(model.__table__.c.keys()), {row["column_name"] for row in columns})
            if existing_team:
                self.assertEqual(
                    1,
                    await connection.fetchval(
                        "SELECT count(*) FROM shinobi.team_members WHERE team_id=$1", existing_team
                    ),
                )
            user = await connection.fetchval(
                "INSERT INTO auth.telegram_users(telegram_id) VALUES(987654321) RETURNING user_id"
            )
            village = await connection.fetchval("SELECT village_id FROM villages.villages WHERE code='konoha'")
            building_type = await connection.fetchval("SELECT building_type_id FROM villages.building_types LIMIT 1")
            building = await connection.fetchval(
                "INSERT INTO villages.village_buildings(village_id,building_type_id,name) VALUES($1,$2,'Native farm') RETURNING village_building_id",
                village,
                building_type,
            )
            with self.assertRaises(asyncpg.ForeignKeyViolationError):
                async with connection.transaction():
                    await connection.execute(
                        "INSERT INTO villages.building_staff(village_building_id,character_id) VALUES($1,999999999)",
                        building,
                    )
            await connection.execute(
                "INSERT INTO villages.village_changes(actor_user_id,village_id,section,entry_id,before,after,submission_key,request_digest,result) VALUES($1,$2,'profile',$2,'{}','{}','one',$3,'{}')",
                user,
                village,
                "a" * 64,
            )
            with self.assertRaises(asyncpg.UniqueViolationError):
                async with connection.transaction():
                    await connection.execute(
                        "INSERT INTO villages.village_changes(actor_user_id,village_id,section,entry_id,after,submission_key,request_digest,result) VALUES($1,$2,'profile',$2,'{}','one',$3,'{}')",
                        user,
                        village,
                        "b" * 64,
                    )
            for statement in (
                "UPDATE villages.village_changes SET reason='rewrite'",
                "DELETE FROM villages.village_changes",
            ):
                with self.assertRaises(asyncpg.RaiseError):
                    async with connection.transaction():
                        await connection.execute(statement)
        finally:
            await connection.close()

    async def test_clean_upgrade_constraints_and_immutable_audit(self):
        scripts = ScriptDirectory.from_config(Config("alembic.ini"))
        await self.upgrade(reversed(list(scripts.walk_revisions("base", "head"))))
        await self.assert_constraints()

    async def test_current_upgrade_preserves_existing_team_members(self):
        scripts = ScriptDirectory.from_config(Config("alembic.ini"))
        await self.upgrade(reversed(list(scripts.walk_revisions("base", "p95e01444a89"))))
        connection = await asyncpg.connect(DSN, database=self.name)
        try:
            user = await connection.fetchval(
                "INSERT INTO auth.telegram_users(telegram_id) VALUES(123456789) RETURNING user_id"
            )
            village = await connection.fetchval("SELECT village_id FROM villages.villages WHERE code='konoha'")
            character = await connection.fetchval(
                "INSERT INTO shinobi.characters(user_id,village_id,name,status,is_active) VALUES($1,$2,'Existing','active',false) RETURNING character_id",
                user,
                village,
            )
            team = await connection.fetchval(
                "INSERT INTO shinobi.teams(village_id,name) VALUES($1,'Existing team') RETURNING team_id", village
            )
            await connection.execute(
                "INSERT INTO shinobi.team_members(team_id,character_id,role) VALUES($1,$2,'Leader')", team, character
            )
        finally:
            await connection.close()
        await self.upgrade([scripts.get_revision("q06f12555b90")])
        await self.assert_constraints(existing_team=team)

    async def test_concurrent_treasury_changes_reject_stale_state_and_roll_back_failed_audit(self):
        scripts = ScriptDirectory.from_config(Config("alembic.ini"))
        await self.upgrade(reversed(list(scripts.walk_revisions("base", "head"))))
        engine = create_async_engine(make_url(DSN).set(drivername="postgresql+asyncpg", database=self.name))
        try:
            async with engine.begin() as connection:
                village = (
                    await connection.execute(sa.select(db.Village.village_id).where(db.Village.code == "konoha"))
                ).scalar_one()
                await connection.execute(
                    sa.update(db.Village)
                    .where(db.Village.village_id == village)
                    .values(budget_confirmed_at=sa.func.now())
                )
                await connection.execute(
                    sa.insert(db.VillageBudgetTransaction).values(
                        village_id=village,
                        amount_ryo=100,
                        balance_before_ryo=0,
                        balance_after_ryo=100,
                        category="opening_balance",
                        description="Confirmed opening balance",
                    )
                )
                for telegram_id in (987600001, 987600002):
                    user = (
                        await connection.execute(
                            sa.insert(db.TelegramUser)
                            .values(telegram_id=telegram_id)
                            .returning(db.TelegramUser.user_id)
                        )
                    ).scalar_one()
                    await connection.execute(sa.insert(db.VillageAdmin).values(user_id=user, village_id=village))
            service = VillageAdministrationService(OperationFactory(_PostgresManager(engine)))
            editor = await service.get_editor(telegram_id=987600001, village_id=village, section="treasury")
            requests = [
                dict(
                    telegram_id=telegram_id,
                    village_id=village,
                    section="treasury",
                    values={"amount_ryo": -60, "description": "Repair"},
                    expected_revision=editor["revision"],
                    submission_key="shared-key",
                    reason="Approved repair",
                )
                for telegram_id in (987600001, 987600002)
            ]
            results = await asyncio.gather(
                *(service.save_change(**request) for request in requests), return_exceptions=True
            )
            self.assertEqual(1, sum(isinstance(result, ConflictError) for result in results))
            winner = next(index for index, result in enumerate(results) if isinstance(result, dict))
            self.assertEqual(40, results[winner]["values"]["budget_ryo"])
            retries = await asyncio.gather(*(service.save_change(**requests[winner]) for _ in range(2)))
            self.assertEqual([results[winner], results[winner]], retries)
            async with engine.begin() as connection:
                self.assertEqual(
                    2,
                    (
                        await connection.execute(sa.select(sa.func.count()).select_from(db.VillageBudgetTransaction))
                    ).scalar_one(),
                )
                await connection.execute(
                    sa.text(
                        "CREATE FUNCTION villages.reject_test_audit() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'Reject test audit'; END; $$"
                    )
                )
                await connection.execute(
                    sa.text(
                        "CREATE TRIGGER reject_test_audit BEFORE INSERT ON villages.village_changes FOR EACH ROW EXECUTE FUNCTION villages.reject_test_audit()"
                    )
                )
            current = await service.get_editor(telegram_id=987600001, village_id=village, section="treasury")
            with self.assertRaises(sa.exc.DBAPIError):
                await service.save_change(
                    telegram_id=987600001,
                    village_id=village,
                    section="treasury",
                    values={"amount_ryo": 10, "description": "Rejected"},
                    expected_revision=current["revision"],
                    submission_key="rollback",
                    reason="Test atomicity",
                )
            self.assertEqual(
                40,
                (await service.get_editor(telegram_id=987600001, village_id=village, section="treasury"))["values"][
                    "budget_ryo"
                ],
            )
            async with engine.begin() as connection:
                self.assertEqual(
                    2,
                    (
                        await connection.execute(sa.select(sa.func.count()).select_from(db.VillageBudgetTransaction))
                    ).scalar_one(),
                )
                self.assertEqual(
                    1, (await connection.execute(sa.select(sa.func.count()).select_from(db.VillageChange))).scalar_one()
                )
        finally:
            await engine.dispose()
