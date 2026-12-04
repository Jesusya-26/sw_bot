"""Exercise visibility SQL and explicit genome restrictions on real PostgreSQL."""

import unittest

import asyncpg
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import create_async_engine

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.bootstrap.services import create_services
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business.documents import MemoryDocumentStore
from tests.db import test_attachments as fixture


@unittest.skipUnless(fixture.DSN, "requires disposable SW_ATTACHMENTS_TEST_URL")
class VisibilityPostgresTests(unittest.IsolatedAsyncioTestCase):
    name: str
    url: URL
    asyncSetUp = fixture.AttachmentPostgresTests.asyncSetUp
    asyncTearDown = fixture.AttachmentPostgresTests.asyncTearDown
    upgrade = fixture.AttachmentPostgresTests.upgrade

    async def test_current_roles_and_genome_requirements_apply_to_real_queries(self):
        await self.upgrade("head")
        conn = await asyncpg.connect(fixture.DSN, database=self.name)
        try:
            await conn.execute(
                "INSERT INTO auth.telegram_users(telegram_id,is_superadmin) VALUES(101,false),(102,false),(103,true)"
            )
            users = dict(await conn.fetch("SELECT telegram_id,user_id FROM auth.telegram_users"))
            village = await conn.fetchval("SELECT village_id FROM villages.villages WHERE code='konoha'")
            await conn.execute("INSERT INTO auth.village_admins(user_id,village_id) VALUES($1,$2)", users[102], village)
            player = await conn.fetchval(
                "INSERT INTO shinobi.characters(user_id,village_id,name,status) VALUES($1,$2,'Player','active') RETURNING character_id",
                users[101],
                village,
            )
            protected = await conn.fetchval(
                "INSERT INTO shinobi.characters(user_id,village_id,name,status) VALUES($1,$2,'Protected','active') RETURNING character_id",
                users[103],
                village,
            )
            genome = await conn.fetchval(
                "INSERT INTO shinobi.elements(code,name,kind,is_dojutsu,has_chakra_control) VALUES('visibility_eye','Eye','kekkei_genkai',true,false) RETURNING element_id"
            )
            technique = await conn.fetchval(
                "INSERT INTO shinobi.combat_techniques(name,required_element_id,access_reviewed) VALUES('Eye technique',$1,true) RETURNING combat_technique_id",
                genome,
            )
            hidden = await conn.fetchval(
                "INSERT INTO shinobi.combat_techniques(name) VALUES('Unreviewed') RETURNING combat_technique_id"
            )
            with self.assertRaises(asyncpg.ForeignKeyViolationError):
                await conn.execute(
                    "UPDATE shinobi.combat_techniques SET required_element_id=9223372036854775807 WHERE combat_technique_id=$1",
                    technique,
                )
        finally:
            await conn.close()
        engine = create_async_engine(self.url)
        services = create_services(fixture.PostgresManager(engine), documents=MemoryDocumentStore())
        try:
            with self.assertRaises(AccessDeniedError):
                await services.character_queries.get_dossier(telegram_id=102, character_id=protected)
            roster = await services.villages.get_section(telegram_id=101, village_id=village, section="shinobi")
            self.assertTrue(all(not row["can_open_dossier"] for row in roster["items"]))
            for technique_id in (technique, hidden):
                with self.assertRaises(ApplicationValidationError):
                    await services.catalogs.get_entry(telegram_id=101, kind="combat", entry_id=technique_id)
            conn = await asyncpg.connect(fixture.DSN, database=self.name)
            try:
                await conn.execute(
                    "INSERT INTO shinobi.character_elements(character_id,element_id) VALUES($1,$2)", player, genome
                )
            finally:
                await conn.close()
            self.assertEqual(
                (await services.catalogs.get_entry(telegram_id=101, kind="combat", entry_id=technique))["name"],
                "Eye technique",
            )
            self.assertTrue(
                (await services.character_queries.get_dossier(telegram_id=103, character_id=protected)).sections
            )
        finally:
            await engine.dispose()
