"""Exercise identity, permissions and character changes against real SQL storage."""

import asyncio
import unittest
from contextlib import asynccontextmanager
from dataclasses import FrozenInstanceError
from unittest.mock import Mock, patch

from sqlalchemy import create_engine, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError

from sw_bot.application import errors, policies
from sw_bot.application.identity import Actor
from sw_bot.application.operations import OperationFactory
from sw_bot.config import SWAPIConfig
from sw_bot.database.manager import PostgresConnectionManager
from sw_bot.modules.characters.service import CharacterService
from sw_bot.modules.identity.service import IdentityService
from sw_bot.shared.errors.common import AccessDeniedError


class FoundationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        self.addCleanup(self.engine.dispose)
        with self.engine.begin() as connection:
            connection.execute(
                text(
                    """
                CREATE TABLE telegram_users (
                    user_id INTEGER PRIMARY KEY, telegram_id BIGINT NOT NULL UNIQUE,
                    is_blocked BOOLEAN NOT NULL, is_superadmin BOOLEAN NOT NULL,
                    is_questionnaire_reviewer BOOLEAN NOT NULL DEFAULT FALSE
                )
            """
                )
            )
            connection.execute(text("CREATE TABLE village_admins (user_id INTEGER, village_id INTEGER)"))
            connection.execute(
                text(
                    """
                CREATE TABLE characters (
                    character_id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL,
                    name TEXT NOT NULL, village_id INTEGER, rank_id INTEGER, clan_id INTEGER,
                    status TEXT NOT NULL, is_active BOOLEAN NOT NULL,
                    biography TEXT, notes TEXT
                )
            """
                )
            )
            connection.execute(text("CREATE UNIQUE INDEX one_active ON characters(user_id) WHERE is_active"))
            connection.execute(
                text(
                    "INSERT INTO telegram_users (user_id, telegram_id, is_blocked, is_superadmin) VALUES (1, 101, 0, 0), (2, 102, 0, 1), (3, 103, 1, 1)"
                )
            )
            connection.execute(text("INSERT INTO village_admins VALUES (1, 7), (1, 8), (3, 7)"))
            connection.execute(
                text(
                    """
                INSERT INTO characters VALUES
                    (11, 1, 'First', 7, 2, NULL, 'active', 1, 'private bio', 'private note'),
                    (12, 1, 'Second', 8, NULL, 3, 'active', 0, NULL, NULL),
                    (13, 1, 'Pending', NULL, NULL, NULL, 'pending', 0, NULL, NULL),
                    (14, 1, 'Dead', 7, NULL, NULL, 'dead', 0, NULL, NULL),
                    (21, 2, 'Foreign', 7, NULL, NULL, 'active', 1, NULL, NULL)
            """
                )
            )
        self.statements = []
        self.manager = PostgresConnectionManager(SWAPIConfig.get_example().db.master, None, Mock())
        self.connection_patch = patch.object(self.manager, "get_connection", self.connection)
        self.connection_patch.start()
        self.addCleanup(self.connection_patch.stop)
        self.operations = OperationFactory(self.manager)
        self.characters = CharacterService(self.operations)
        self.identities = IdentityService(self.operations)

    @asynccontextmanager
    async def connection(self):
        with self.engine.connect().execution_options(schema_translate_map={"auth": None, "shinobi": None}) as real:
            statements = self.statements

            class Adapter:
                @asynccontextmanager
                async def begin(self):
                    with real.begin():
                        yield self

                async def execute(self, statement, *args, **kwargs):
                    statements.append(str(statement.compile(dialect=postgresql.dialect())))
                    return real.execute(statement, *args, **kwargs)

            yield Adapter()

    def active_ids(self):
        with self.engine.connect() as connection:
            return (
                connection.execute(text("SELECT character_id FROM characters WHERE user_id=1 AND is_active"))
                .scalars()
                .all()
            )

    async def test_actor_uses_database_flags_and_village_assignments(self):
        actor = await self.identities.get_actor(telegram_id=101)
        self.assertEqual(1, actor.user_id)
        self.assertFalse(actor.is_blocked)
        self.assertFalse(actor.is_superadmin)
        self.assertEqual(frozenset({7, 8}), actor.admin_village_ids)
        self.assertEqual(len(self.statements), 1)
        with self.assertRaises(FrozenInstanceError):
            actor.is_superadmin = True

    async def test_locked_lookup_reads_village_assignments_after_locking_account(self):
        async with self.operations.by_telegram_id(101, lock_user=True) as operation:
            self.assertEqual(operation.actor.admin_village_ids, frozenset({7, 8}))
        self.assertEqual(len(self.statements), 2)
        self.assertIn("FOR UPDATE", self.statements[0])
        self.assertIn("auth.village_admins", self.statements[1])

    async def test_unknown_identity_does_not_register_a_user(self):
        with self.assertRaises(errors.UnknownActorError):
            await self.identities.get_actor(telegram_id=999)
        with self.engine.connect() as connection:
            self.assertEqual(3, connection.execute(text("SELECT count(*) FROM telegram_users")).scalar_one())

    async def test_blocked_superadmin_cannot_start_an_operation(self):
        with self.assertRaises(errors.BlockedActorError):
            await self.characters.get_active(telegram_id=103)

    async def test_internal_identity_lookup_uses_same_operation_connection(self):
        async with self.operations.by_user_id(1) as operation:
            self.assertEqual(
                101,
                (
                    await operation.connection.execute(text("SELECT telegram_id FROM telegram_users WHERE user_id=1"))
                ).scalar_one(),
            )
            self.assertEqual(1, operation.actor.user_id)
        with self.assertRaises(errors.UnknownActorError):
            async with self.operations.by_user_id(999):
                self.fail("Unknown actors must not enter an operation")

    async def test_operation_rolls_back_all_changes_on_failure(self):
        with self.assertRaisesRegex(ValueError, "invalid second change"):
            async with self.operations.by_user_id(1) as operation:
                await operation.connection.execute(text("UPDATE characters SET name='Changed' WHERE character_id=11"))
                raise ValueError("invalid second change")
        self.assertEqual("First", (await self.characters.get_active(telegram_id=101)).name)

    async def test_cancelled_operation_restores_selection(self):
        changed = asyncio.Event()
        release = asyncio.Event()

        async def interrupted_operation():
            async with self.operations.by_telegram_id(101, lock_user=True) as operation:
                await operation.connection.execute(text("UPDATE characters SET is_active=0 WHERE user_id=1"))
                changed.set()
                await release.wait()

        task = asyncio.create_task(interrupted_operation())
        try:
            await asyncio.wait_for(changed.wait(), timeout=5)
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual([11], self.active_ids())

    async def test_village_scope_rejects_foreign_and_global_targets(self):
        actor = await self.identities.get_actor(telegram_id=101)
        policies.require_village_admin(actor, 7)
        for village_id in (9, None):
            with self.subTest(village_id=village_id), self.assertRaises(AccessDeniedError):
                policies.require_village_admin(actor, village_id)
        superadmin = await self.identities.get_actor(telegram_id=102)
        policies.require_village_admin(superadmin, None)
        policies.require_village_admin(superadmin, 9)

    async def test_blocking_precedes_all_privileged_policy_branches(self):
        actor = Actor(3, True, True, frozenset({7}))
        for check in (
            lambda: policies.require_village_admin(actor, 7),
            lambda: policies.require_owner(actor, 3, entity="character", entity_id=11),
        ):
            with self.assertRaises(errors.BlockedActorError):
                check()

    async def test_active_character_summary_has_no_private_profile_fields(self):
        summary = await self.characters.get_active(telegram_id=101)
        self.assertEqual(
            (11, "First", 7, 2, None, "active", True),
            (
                summary.character_id,
                summary.name,
                summary.village_id,
                summary.rank_id,
                summary.clan_id,
                summary.status,
                summary.is_active,
            ),
        )
        self.assertFalse(hasattr(summary, "notes"))
        self.assertFalse(hasattr(summary, "biography"))
        with self.assertRaises(FrozenInstanceError):
            summary.name = "Changed"

    async def test_account_without_active_character_returns_none(self):
        with self.engine.begin() as connection:
            connection.execute(text("UPDATE characters SET is_active=0 WHERE user_id=1"))
        self.assertIsNone(await self.characters.get_active(telegram_id=101))

    async def test_select_active_commits_switch_with_owner_lock_before_character_queries(self):
        summary = await self.characters.select_active(telegram_id=101, character_id=12)
        self.assertEqual((12, True), (summary.character_id, summary.is_active))
        self.assertEqual([12], self.active_ids())
        owner_lock = next(
            index for index, sql in enumerate(self.statements) if "auth.telegram_users" in sql and "FOR UPDATE" in sql
        )
        character_read = next(index for index, sql in enumerate(self.statements) if "shinobi.characters" in sql)
        self.assertLess(owner_lock, character_read)

    async def test_selecting_already_active_character_is_idempotent(self):
        summary = await self.characters.select_active(telegram_id=101, character_id=11)
        self.assertEqual(11, summary.character_id)
        self.assertEqual([11], self.active_ids())

    async def test_foreign_target_cannot_be_selected_even_by_superadmin(self):
        with self.assertRaises(AccessDeniedError):
            await self.characters.select_active(telegram_id=102, character_id=12)
        self.assertEqual([11], self.active_ids())

    async def test_missing_pending_and_dead_targets_preserve_previous_selection(self):
        for target, error in (
            (999, errors.CharacterNotFoundError),
            (13, errors.CharacterUnavailableError),
            (14, errors.CharacterUnavailableError),
        ):
            with self.subTest(target=target), self.assertRaises(error):
                await self.characters.select_active(telegram_id=101, character_id=target)
            self.assertEqual([11], self.active_ids())

    async def test_failed_switch_restores_previous_selection(self):
        with self.engine.begin() as connection:
            connection.execute(
                text(
                    """
                CREATE TRIGGER refuse_selection BEFORE UPDATE OF is_active ON characters
                WHEN NEW.character_id=12 AND NEW.is_active=1
                BEGIN SELECT RAISE(ABORT, 'target unavailable'); END
            """
                )
            )
        with self.assertRaisesRegex(IntegrityError, "target unavailable"):
            await self.characters.select_active(telegram_id=101, character_id=12)
        self.assertEqual([11], self.active_ids())


if __name__ == "__main__":
    unittest.main()
