"""Migration and concurrency checks on a disposable, explicitly configured PostgreSQL database."""

import asyncio
import importlib
import os
import unittest
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import asyncpg
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.modules.attachments.service import AttachmentService
from sw_bot.modules.shinobipass.service import ShinobipassService
from sw_bot.modules.workflow.queries import RequestQueries
from tests.db import test_attachments as migration_fixture
from tests.services.test_attachments import PNG, MemoryDocuments

DSN = os.environ.get("SW_SHINOBIPASS_TEST_URL")
REVISION = "sw_bot.database.migrations.versions.2026-11-16_c613b7a40210_shinobipass"
EDITOR_REVISION = "sw_bot.database.migrations.versions.2026-11-19_8ebc47df56e2_dossier_editor"
DEFAULT_APPEARANCE_REVISION = "sw_bot.database.migrations.versions.2026-11-28_39a12d28c47b_default_dossier_appearance"


@unittest.skipUnless(DSN, "requires disposable SW_SHINOBIPASS_TEST_URL with database creation privileges")
class ShinobipassPostgresTests(unittest.IsolatedAsyncioTestCase):
    upgrade = migration_fixture.AttachmentPostgresTests.upgrade

    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(DSN, database="postgres")
        self.name = "sw_pass_" + uuid4().hex[:12]
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.engine = None
        self.addAsyncCleanup(self.cleanup_database)
        self.url = make_url(DSN).set(drivername="postgresql+asyncpg", database=self.name)
        await self.upgrade("head")
        self.engine = create_async_engine(self.url)
        self.operations = OperationFactory(migration_fixture.PostgresManager(self.engine))
        self.service = ShinobipassService(self.operations)
        async with self.engine.begin() as conn:
            await conn.execute(
                sa.insert(db.TelegramUser),
                [{"user_id": n, "telegram_id": n, "is_superadmin": n == 73002} for n in (73001, 73002, 73003)],
            )
            self.village = (
                await conn.execute(
                    sa.insert(db.Village).values(code="pass_test", name="Pass test").returning(db.Village.village_id)
                )
            ).scalar_one()
            await conn.execute(
                sa.insert(db.Character).values(
                    character_id=73001, user_id=73001, name="Test", village_id=self.village, status="active"
                )
            )

    async def cleanup_database(self):
        if self.engine is not None:
            await self.engine.dispose()
        await self.admin.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=$1 AND pid<>pg_backend_pid()",
            self.name,
        )
        await self.admin.execute(f'DROP DATABASE IF EXISTS "{self.name}"')
        await self.admin.close()

    async def test_two_workers_claim_a_scheduled_publication_once(self):
        from sw_bot.modules.notifications.service import NotificationService

        reader = self.service.content
        worker = NotificationService(migration_fixture.PostgresManager(self.engine))
        fields = dict(
            telegram_id=73002,
            title="SWAY",
            body="Hello",
            feature_key="sway",
            kind="early_access",
            audience="all",
            operation_key="once",
            publish_at=(datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
        )
        await reader.publish(**fields)
        await reader.publish(**fields)
        self.assertFalse(await reader.feature_available(telegram_id=73001, feature_key="sway"))
        async with self.engine.begin() as conn:
            await conn.execute(
                sa.update(db.ShinobipassContent).values(publish_at=datetime.now(timezone.utc) - timedelta(minutes=1))
            )
        seen = []

        async def send(job):
            seen.append((job.telegram_id, job.payload["body"]))

        await asyncio.gather(worker.run_once(send), worker.run_once(send))
        self.assertEqual(sorted(seen), [(73001, "Hello"), (73002, "Hello"), (73003, "Hello")])
        self.assertTrue(await reader.feature_available(telegram_id=73001, feature_key="sway"))
        self.assertEqual(await worker.run_once(send), 0)

    async def test_upgrade_downgrade_retains_game_records(self):
        revision = importlib.import_module(REVISION)
        editor = importlib.import_module(EDITOR_REVISION)
        standard = importlib.import_module(DEFAULT_APPEARANCE_REVISION)
        publications = importlib.import_module(
            "sw_bot.database.migrations.versions.2026-12-16_3ab7c481d901_publication_schedule"
        )
        async with self.engine.begin() as conn:

            def verify_and_downgrade(sync):
                context = MigrationContext.configure(sync)
                with Operations.context(context):
                    publications.downgrade()
                    standard.downgrade()
                    editor.downgrade()
                    revision.downgrade()
                self.assertNotIn("shinobipass_memberships", sa.inspect(sync).get_table_names(schema="auth"))
                self.assertEqual(
                    1,
                    sync.execute(
                        sa.select(sa.func.count()).select_from(db.Character).where(db.Character.character_id == 73001)
                    ).scalar_one(),
                )
                with Operations.context(context):
                    revision.upgrade()
                    editor.upgrade()
                    standard.upgrade()
                    publications.upgrade()
                for model in (
                    db.ShinobipassMembership,
                    db.ShinobipassAction,
                    db.DossierAppearance,
                    db.ShinobipassContent,
                ):
                    actual = sa.inspect(sync).get_columns(model.__tablename__, schema=model.__table__.schema)
                    self.assertEqual(set(model.__table__.c.keys()), {column["name"] for column in actual})

            await conn.run_sync(verify_and_downgrade)

    async def test_editor_retains_legacy_settings_and_prevents_stale_saves(self):
        await self.service.grant(
            telegram_id=73002,
            user_id=73001,
            days=30,
            reason="Test",
            operation_key="editor",
        )
        appearance = self.service.appearance
        await appearance.set(telegram_id=73001, character_id=73001, theme="scroll", title="Legacy", tagline="Quote")
        snapshot = await appearance.editor(telegram_id=73001, character_id=73001)
        self.assertEqual((0, []), (snapshot["editor_revision"], snapshot["designs"]))
        ids = {"telegram_id": 73001, "character_id": 73001}
        results = await asyncio.gather(
            appearance.save_designs(**ids, revision=0, designs=[{"name": "First"}]),
            appearance.save_designs(**ids, revision=0, designs=[{"name": "Second"}]),
            return_exceptions=True,
        )
        self.assertIn(1, results)
        self.assertEqual(1, sum(isinstance(result, ConflictError) for result in results))
        snapshot = await appearance.editor(**ids)
        self.assertEqual(("scroll", "Legacy", "Quote"), (snapshot["theme"], snapshot["title"], snapshot["tagline"]))
        self.assertIn(snapshot["designs"], [[{"name": "First"}], [{"name": "Second"}]])
        await self.service.revoke(telegram_id=73002, user_id=73001, reason="Test", operation_key="editor-revoke")
        with self.assertRaises(ApplicationValidationError):
            await appearance.editor(**ids)
        await self.service.grant(
            telegram_id=73002,
            user_id=73001,
            days=30,
            reason="Test",
            operation_key="editor-renew",
        )
        self.assertEqual(snapshot, await appearance.editor(**ids))
        self.assertEqual(
            2, await appearance.save_designs(**ids, revision=1, designs=snapshot["designs"], use_default=True)
        )
        self.assertIsNone(await appearance.get(**ids))
        default = await appearance.editor(**ids)
        self.assertTrue(default["use_default"])
        self.assertEqual(snapshot["designs"], default["designs"])
        self.assertEqual(3, await appearance.save_designs(**ids, revision=2, designs=default["designs"]))
        self.assertEqual("Legacy", (await appearance.get(**ids))["title"])

    async def test_concurrent_grants_and_retries_do_not_lose_or_duplicate_days(self):
        async def grant(days, key):
            return await self.service.grant(
                telegram_id=73002, user_id=73001, days=days, reason="Test", operation_key=key
            )

        started = datetime.now(timezone.utc)
        await asyncio.wait_for(asyncio.gather(grant(15, "one"), grant(20, "two"), grant(15, "one")), timeout=10)
        status = await self.service.status(telegram_id=73001)
        self.assertGreaterEqual(status.expires_at, started + timedelta(days=35))
        self.assertLess(status.expires_at, started + timedelta(days=35, seconds=10))
        async with self.engine.begin() as conn:
            self.assertEqual(
                2, (await conn.execute(sa.select(sa.func.count()).select_from(db.ShinobipassAction))).scalar_one()
            )

    async def test_pending_free_upload_reserves_the_only_image_slot(self):
        store = MemoryDocuments()
        service = AttachmentService(self.operations, store)
        entered, release = asyncio.Event(), asyncio.Event()

        async def wait_for_release():
            entered.set()
            await asyncio.wait_for(release.wait(), timeout=10)

        store.before_put = wait_for_release

        async def upload(key):
            return await service.upload(
                telegram_id=73001,
                target_kind="character",
                target_id=73001,
                content=PNG,
                filename="photo.png",
                submission_key=key,
            )

        first = asyncio.create_task(upload("first"))
        try:
            await asyncio.wait_for(entered.wait(), timeout=5)
            with self.assertRaises(ApplicationValidationError):
                await asyncio.wait_for(upload("second"), timeout=5)
        finally:
            release.set()
            await first
        page = await service.list_for_target(telegram_id=73001, target_kind="character", target_id=73001)
        self.assertEqual(1, len(page.items))

    async def test_priority_uses_current_membership_on_postgresql(self):
        async with self.engine.begin() as conn:
            for n, user_id in ((73001, 73003), (73002, 73001)):
                await conn.execute(
                    sa.insert(db.Request).values(
                        request_id=n,
                        request_type="manual_adjustment",
                        submitter_user_id=user_id,
                        subject_village_id=self.village,
                        submitter_comment="Test",
                    )
                )
        await self.service.grant(telegram_id=73002, user_id=73001, days=30, reason="Test", operation_key="priority")
        queries = RequestQueries(self.operations)
        rows = await queries.list_review_queue(telegram_id=73002)
        self.assertEqual([73002, 73001], [row.request_id for row in rows])

    async def test_cancelled_inflight_upload_stays_hidden_and_cleans_its_object(self):
        store = MemoryDocuments()
        service = AttachmentService(self.operations, store)
        entered, release = asyncio.Event(), asyncio.Event()

        async def wait_for_release():
            entered.set()
            await asyncio.wait_for(release.wait(), timeout=10)

        store.before_put = wait_for_release
        task = asyncio.create_task(
            service.upload(
                telegram_id=73001,
                target_kind="character",
                target_id=73001,
                content=PNG,
                filename="photo.png",
                submission_key="cancelled",
            )
        )
        try:
            await asyncio.wait_for(entered.wait(), timeout=5)
            self.assertEqual(
                1, await service.cancel_pending(telegram_id=73001, target_kind="character", target_id=73001)
            )
        finally:
            release.set()
        with self.assertRaises(ConflictError):
            await task
        page = await service.list_for_target(telegram_id=73001, target_kind="character", target_id=73001)
        self.assertEqual((), page.items)
        self.assertEqual(0, page.pending_count)
        self.assertEqual({}, store.objects)
