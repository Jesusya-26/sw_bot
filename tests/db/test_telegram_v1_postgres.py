"""Run against an explicitly configured, disposable migrated PostgreSQL database."""

import asyncio
import os
import secrets
import unittest

import asyncpg

DSN = os.environ.get("SW_BOT_TEST_DATABASE_DSN")


@unittest.skipUnless(DSN, "requires SW_BOT_TEST_DATABASE_DSN pointing to a disposable database")
class TelegramPostgresTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.connection = await asyncpg.connect(DSN)
        self.transaction = self.connection.transaction()
        await self.transaction.start()
        self.user_id = await self.connection.fetchval(
            "INSERT INTO auth.telegram_users (telegram_id) VALUES ($1) RETURNING user_id", secrets.randbits(50)
        )

    async def asyncTearDown(self):
        await self.transaction.rollback()
        await self.connection.close()

    async def expect_rejected(self, sql, *args):
        with self.assertRaises(asyncpg.PostgresError):
            async with self.connection.transaction():
                await self.connection.execute(sql, *args)

    async def character(self):
        return await self.connection.fetchval(
            "INSERT INTO shinobi.characters (user_id,name,status,is_active) VALUES ($1,'test','active',true) RETURNING character_id",
            self.user_id,
        )

    async def test_header_cannot_be_created_final(self):
        await self.expect_rejected(
            "INSERT INTO workflow.requests (request_type,status,submitter_user_id,reviewer_user_id,decided_at) "
            "VALUES ('character_profile','approved',$1,$1,now())",
            self.user_id,
        )

    async def test_incomplete_request_can_be_cancelled_but_not_approved(self):
        request_id = await self.connection.fetchval(
            "INSERT INTO workflow.requests (request_type,submitter_user_id) VALUES ('post',$1) RETURNING request_id",
            self.user_id,
        )
        await self.expect_rejected(
            "UPDATE workflow.requests SET status='approved',reviewer_user_id=$1,decided_at=now() WHERE request_id=$2",
            self.user_id,
            request_id,
        )
        await self.connection.execute(
            "UPDATE workflow.requests SET status='cancelled',decided_at=now() WHERE request_id=$1", request_id
        )
        self.assertEqual(
            "cancelled",
            await self.connection.fetchval("SELECT status FROM workflow.requests WHERE request_id=$1", request_id),
        )

    async def test_one_playable_character_even_when_not_selected(self):
        await self.character()
        await self.expect_rejected(
            "INSERT INTO shinobi.characters (user_id,name,status,is_active) VALUES ($1,'second','active',false)",
            self.user_id,
        )

    async def test_archived_character_cannot_remain_selected(self):
        await self.expect_rejected(
            "INSERT INTO shinobi.characters (user_id,name,status,is_active) VALUES ($1,'archive','archived',true)",
            self.user_id,
        )

    async def test_wallet_ledger_applies_once_and_rolls_back_failures(self):
        character_id = await self.character()
        await self.connection.execute("INSERT INTO shinobi.character_wallets (character_id) VALUES ($1)", character_id)

        async def move(key, amount):
            return await self.connection.fetchrow(
                "INSERT INTO shinobi.wallet_transactions (character_id,amount_ryo,operation_key,description,created_by) VALUES ($1,$2,$3,'test',$4) RETURNING *",
                character_id,
                amount,
                key,
                self.user_id,
            )

        first = await move("first", 50)
        self.assertEqual((0, 50), (first["balance_before_ryo"], first["balance_after_ryo"]))
        with self.assertRaises(asyncpg.PostgresError):
            async with self.connection.transaction():
                await move("first", 50)
        with self.assertRaises(asyncpg.PostgresError):
            async with self.connection.transaction():
                await move("negative", -51)
        self.assertEqual(
            50,
            await self.connection.fetchval(
                "SELECT balance_ryo FROM shinobi.character_wallets WHERE character_id=$1", character_id
            ),
        )
        await self.expect_rejected(
            "UPDATE shinobi.character_wallets SET balance_ryo=100 WHERE character_id=$1", character_id
        )
        await self.expect_rejected(
            "UPDATE shinobi.wallet_transactions SET amount_ryo=1 WHERE wallet_transaction_id=$1",
            first["wallet_transaction_id"],
        )

    async def test_submitted_snapshot_is_immutable(self):
        request_id = await self.connection.fetchval(
            "INSERT INTO workflow.requests (request_type,submitter_user_id) VALUES ('character_profile',$1) RETURNING request_id",
            self.user_id,
        )
        await self.connection.execute(
            "INSERT INTO workflow.dossier_imports (request_id,snapshot) VALUES ($1,'{}')", request_id
        )
        await self.expect_rejected(
            "UPDATE workflow.dossier_imports SET snapshot='{\"changed\":true}' WHERE request_id=$1", request_id
        )

    async def test_social_learning_state_roundtrips_without_invented_default(self):
        character_id = await self.character()
        technique_id = await self.connection.fetchval(
            "INSERT INTO shinobi.social_techniques (name) VALUES ('state-test') RETURNING social_technique_id",
        )
        row_id = await self.connection.fetchval(
            "INSERT INTO shinobi.character_social_techniques (character_id,social_technique_id,status) "
            "VALUES ($1,$2,'sealed') RETURNING character_social_technique_id",
            character_id,
            technique_id,
        )
        self.assertEqual(
            "sealed",
            await self.connection.fetchval(
                "SELECT status FROM shinobi.character_social_techniques WHERE character_social_technique_id=$1",
                row_id,
            ),
        )
        await self.connection.execute(
            "UPDATE shinobi.character_social_techniques SET status=NULL WHERE character_social_technique_id=$1",
            row_id,
        )
        self.assertIsNone(
            await self.connection.fetchval(
                "SELECT status FROM shinobi.character_social_techniques WHERE character_social_technique_id=$1",
                row_id,
            )
        )

    async def test_original_source_cannot_be_rewritten_or_deleted(self):
        source_id = await self.connection.fetchval(
            "INSERT INTO workflow.dossier_sources "
            "(owner_user_id,source_kind,file_name,storage_key,sha256,byte_size,extracted_text) "
            "VALUES ($1,'text','dossier.txt',$2,$3,8,'original') RETURNING source_id",
            self.user_id,
            f"source-test:{self.user_id}",
            "a" * 64,
        )
        await self.expect_rejected(
            "UPDATE workflow.dossier_sources SET extracted_text='replacement',sha256=$2 WHERE source_id=$1",
            source_id,
            "b" * 64,
        )
        await self.expect_rejected("DELETE FROM workflow.dossier_sources WHERE source_id=$1", source_id)
        row = await self.connection.fetchrow(
            "SELECT extracted_text,sha256 FROM workflow.dossier_sources WHERE source_id=$1",
            source_id,
        )
        self.assertEqual(("original", "a" * 64), tuple(row))

    async def test_closed_draft_cannot_be_changed_or_reopened(self):
        draft_id = await self.connection.fetchval(
            "INSERT INTO workflow.workflow_drafts (owner_user_id,draft_kind,step,payload,is_closed) VALUES ($1,'dossier_import','done','{}',true) RETURNING draft_id",
            self.user_id,
        )
        await self.expect_rejected(
            "UPDATE workflow.workflow_drafts SET payload=$2::jsonb WHERE draft_id=$1", draft_id, '{"changed":true}'
        )
        await self.expect_rejected("UPDATE workflow.workflow_drafts SET is_closed=false WHERE draft_id=$1", draft_id)

    async def test_shared_post_url_is_unique_per_character(self):
        first = await self.character()
        second_user = await self.connection.fetchval(
            "INSERT INTO auth.telegram_users (telegram_id) VALUES ($1) RETURNING user_id", secrets.randbits(50)
        )
        second = await self.connection.fetchval(
            "INSERT INTO shinobi.characters (user_id,name,status) VALUES ($1,'second','active') RETURNING character_id",
            second_user,
        )
        for character_id in (first, second):
            await self.connection.execute(
                "INSERT INTO shinobi.character_posts (character_id,post_type,url,normalized_url,posted_at) VALUES ($1,'co_role','https://example.org/post','https://example.org/post',now())",
                character_id,
            )
        await self.expect_rejected(
            "INSERT INTO shinobi.character_posts (character_id,post_type,url,normalized_url,posted_at) VALUES ($1,'co_role','https://example.org/post#x','https://example.org/post',now())",
            first,
        )


@unittest.skipUnless(DSN, "requires SW_BOT_TEST_DATABASE_DSN pointing to a disposable database")
class TelegramConcurrencyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.first = await asyncpg.connect(DSN)
        self.second = await asyncpg.connect(DSN)
        self.user_id = await self.first.fetchval(
            "INSERT INTO auth.telegram_users (telegram_id) VALUES ($1) RETURNING user_id", secrets.randbits(50)
        )
        self.character_id = await self.first.fetchval(
            "INSERT INTO shinobi.characters (user_id,name,status) VALUES ($1,'concurrency','active') RETURNING character_id",
            self.user_id,
        )

    async def asyncTearDown(self):
        await self.first.close()
        await self.second.close()

    async def test_child_insert_waits_for_parent_decision(self):
        request_id = await self.first.fetchval(
            "INSERT INTO workflow.requests (request_type,submitter_user_id,submitter_comment) VALUES ('manual_adjustment',$1,'test') RETURNING request_id",
            self.user_id,
        )
        transaction = self.first.transaction()
        await transaction.start()
        await self.first.fetchval("SELECT request_id FROM workflow.requests WHERE request_id=$1 FOR UPDATE", request_id)
        task = asyncio.create_task(
            self.second.execute(
                "INSERT INTO workflow.request_wallet_effects (request_id,character_id,amount_ryo) VALUES ($1,$2,10)",
                request_id,
                self.character_id,
            )
        )
        try:
            with self.assertRaises(asyncio.TimeoutError):
                await asyncio.wait_for(asyncio.shield(task), timeout=0.2)
            await self.first.execute(
                "UPDATE workflow.requests SET status='cancelled',decided_at=now() WHERE request_id=$1", request_id
            )
            await transaction.commit()
            with self.assertRaises(asyncpg.PostgresError):
                await task
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def test_concurrent_wallet_movements_serialize_balance(self):
        await self.first.execute("INSERT INTO shinobi.character_wallets (character_id) VALUES ($1)", self.character_id)
        query = "INSERT INTO shinobi.wallet_transactions (character_id,amount_ryo,operation_key,description,created_by) VALUES ($1,$2,$3,'test',$4) RETURNING balance_before_ryo,balance_after_ryo"
        transaction = self.first.transaction()
        await transaction.start()
        await self.first.fetchrow(
            query, self.character_id, 50, "concurrent-first:" + str(self.character_id), self.user_id
        )
        task = asyncio.create_task(
            self.second.fetchrow(
                query, self.character_id, 25, "concurrent-second:" + str(self.character_id), self.user_id
            )
        )
        try:
            with self.assertRaises(asyncio.TimeoutError):
                await asyncio.wait_for(asyncio.shield(task), timeout=0.2)
            await transaction.commit()
            row = await task
            self.assertEqual((50, 75), tuple(row))
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


if __name__ == "__main__":
    unittest.main()
