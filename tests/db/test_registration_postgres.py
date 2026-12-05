"""Registration invariants run only on an explicitly configured disposable PostgreSQL."""

import json
import os
import secrets
import unittest

import asyncpg

DSN = os.environ.get("SW_BOT_TEST_DATABASE_DSN")


@unittest.skipUnless(DSN, "requires SW_BOT_TEST_DATABASE_DSN pointing to a disposable migrated database")
class RegistrationPostgresTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.connection = await asyncpg.connect(DSN)
        self.transaction = self.connection.transaction()
        await self.transaction.start()
        self.user = await self.connection.fetchval(
            "INSERT INTO auth.telegram_users(telegram_id) VALUES($1) RETURNING user_id", secrets.randbits(50)
        )
        self.village = await self.connection.fetchval(
            "INSERT INTO villages.villages(code,name) VALUES($1,'Test village') RETURNING village_id",
            "reg-" + secrets.token_hex(8),
        )

    async def asyncTearDown(self):
        await self.transaction.rollback()
        await self.connection.close()

    async def rejected(self, sql, *args):
        with self.assertRaises(asyncpg.PostgresError):
            async with self.connection.transaction():
                await self.connection.execute(sql, *args)

    async def header(self, kind="character_registration"):
        return await self.connection.fetchval(
            "INSERT INTO workflow.requests(request_type,submitter_user_id,subject_village_id) VALUES($1,$2,$3) RETURNING request_id",
            kind,
            self.user,
            self.village,
        )

    async def registration(self, *, approve=True):
        request = await self.header()
        await self.connection.execute(
            "INSERT INTO workflow.character_registration_request_details(request_id,village_id,questionnaire_url) VALUES($1,$2,'https://t.me/annketa/1')",
            request,
            self.village,
        )
        if approve:
            await self.connection.execute(
                "UPDATE workflow.requests SET status='approved',reviewer_user_id=$1,decided_at=now() WHERE request_id=$2",
                self.user,
                request,
            )
        return request

    async def test_registration_requires_typed_documents_and_optional_origin_is_conditional(self):
        request = await self.header()
        await self.rejected(
            "UPDATE workflow.requests SET status='approved',reviewer_user_id=$1,decided_at=now() WHERE request_id=$2",
            self.user,
            request,
        )
        await self.rejected(
            "INSERT INTO workflow.character_registration_request_details(request_id,village_id,questionnaire_url,clanless_bonus_kind) VALUES($1,$2,'https://t.me/annketa/1','stats')",
            request,
            self.village,
        )
        await self.connection.execute(
            "INSERT INTO workflow.character_registration_request_details(request_id,village_id,questionnaire_url) VALUES($1,$2,'https://t.me/annketa/1')",
            request,
            self.village,
        )
        await self.connection.execute(
            "UPDATE workflow.requests SET status='approved',reviewer_user_id=$1,decided_at=now() WHERE request_id=$2",
            self.user,
            request,
        )

    async def test_new_dossier_import_cannot_omit_permission_or_use_a_pending_one(self):
        permission = await self.registration(approve=False)
        imported = await self.header("character_profile")
        await self.rejected("INSERT INTO workflow.dossier_imports(request_id,snapshot) VALUES($1,'{}')", imported)
        await self.rejected(
            "INSERT INTO workflow.dossier_imports(request_id,snapshot,registration_request_id) VALUES($1,'{}',$2)",
            imported,
            permission,
        )

    async def test_registration_permission_must_belong_to_the_import_owner(self):
        permission = await self.registration()
        other = await self.connection.fetchval(
            "INSERT INTO auth.telegram_users(telegram_id) VALUES($1) RETURNING user_id", secrets.randbits(50)
        )
        imported = await self.connection.fetchval(
            "INSERT INTO workflow.requests(request_type,submitter_user_id,subject_village_id) VALUES('character_profile',$1,$2) RETURNING request_id",
            other,
            self.village,
        )
        await self.rejected(
            "INSERT INTO workflow.dossier_imports(request_id,snapshot,registration_request_id) VALUES($1,'{}',$2)",
            imported,
            permission,
        )

    async def test_submitted_snapshot_is_immutable(self):
        permission = await self.registration()
        imported = await self.header("character_profile")
        await self.connection.execute(
            "INSERT INTO workflow.dossier_imports(request_id,snapshot,registration_request_id) VALUES($1,'{}',$2)",
            imported,
            permission,
        )
        await self.rejected(
            "UPDATE workflow.dossier_imports SET snapshot='{\"changed\":true}' WHERE request_id=$1", imported
        )

    async def test_permission_is_unique_for_characters_and_cannot_be_reassigned(self):
        permission = await self.registration()
        imported = await self.header("character_profile")
        await self.connection.execute(
            "INSERT INTO workflow.dossier_imports(request_id,snapshot,registration_request_id) VALUES($1,'{}',$2)",
            imported,
            permission,
        )
        await self.rejected(
            "INSERT INTO shinobi.characters(user_id,name,status,is_active,creation_request_id) VALUES($1,'Missing permission','dead',false,$2)",
            self.user,
            imported,
        )
        character = await self.connection.fetchval(
            "INSERT INTO shinobi.characters(user_id,name,status,is_active,creation_request_id,registration_request_id) VALUES($1,'First','dead',false,$2,$3) RETURNING character_id",
            self.user,
            imported,
            permission,
        )
        await self.rejected(
            "UPDATE shinobi.characters SET registration_request_id=NULL WHERE character_id=$1", character
        )
        second_import = await self.header("character_profile")
        await self.rejected(
            "INSERT INTO workflow.dossier_imports(request_id,snapshot,registration_request_id) VALUES($1,'{}',$2)",
            second_import,
            permission,
        )

    async def test_registration_details_are_immutable_and_invalid_url_arrays_are_rejected(self):
        request = await self.header()
        for urls in [[True], ["javascript:alert(1)"], ["https://t.me/origins/1"] * 11, {}]:
            await self.rejected(
                "INSERT INTO workflow.character_registration_request_details(request_id,village_id,questionnaire_url,origin_post_urls) VALUES($1,$2,'https://t.me/annketa/1',$3::jsonb)",
                request,
                self.village,
                json.dumps(urls),
            )
        await self.connection.execute(
            "INSERT INTO workflow.character_registration_request_details(request_id,village_id,questionnaire_url) VALUES($1,$2,'https://t.me/annketa/1')",
            request,
            self.village,
        )
        await self.rejected(
            "UPDATE workflow.character_registration_request_details SET origin_post_urls='[]' WHERE request_id=$1",
            request,
        )

    async def test_new_pending_registration_is_unique_and_supersedes_old_permission(self):
        permission = await self.registration()
        await self.registration(approve=False)
        await self.rejected(
            "INSERT INTO workflow.requests(request_type,submitter_user_id,subject_village_id) VALUES('character_registration',$1,$2)",
            self.user,
            self.village,
        )
        imported = await self.header("character_profile")
        await self.rejected(
            "INSERT INTO workflow.dossier_imports(request_id,snapshot,registration_request_id) VALUES($1,'{}',$2)",
            imported,
            permission,
        )
