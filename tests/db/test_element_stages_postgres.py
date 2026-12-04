"""Stage integrity checks against an explicitly configured disposable PostgreSQL database."""

import json
import os
import secrets
import unittest

import asyncpg

DSN = os.environ.get("SW_TEST_POSTGRES_DSN")


@unittest.skipUnless(DSN, "requires a disposable migrated PostgreSQL database")
class ElementStagePostgresTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.connection = await asyncpg.connect(DSN.replace("postgresql+asyncpg://", "postgresql://", 1))
        self.transaction = self.connection.transaction()
        await self.transaction.start()
        self.token = secrets.token_hex(10)
        user_id = await self.connection.fetchval(
            "INSERT INTO auth.telegram_users(telegram_id) VALUES($1) RETURNING user_id", secrets.randbits(50)
        )
        self.character_id = await self.connection.fetchval(
            "INSERT INTO shinobi.characters(user_id,name) VALUES($1,'stage test') RETURNING character_id", user_id
        )
        self.stages = [
            {"code": "rank_1", "name": "1 ранг", "description": "Точное правило", "conditions": []},
            {"code": "rank_2", "name": "2 ранг", "description": "Второе правило", "source": {"node_path": "5"}},
        ]
        self.element_id = await self.connection.fetchval(
            "INSERT INTO shinobi.elements(code,name,kind,is_dojutsu,stages) "
            "VALUES($1,'Dojutsu','kekkei_genkai',true,$2::jsonb) RETURNING element_id",
            self.token,
            json.dumps(self.stages),
        )

    async def asyncTearDown(self):
        await self.transaction.rollback()
        await self.connection.close()

    async def rejected(self, statement, *args):
        with self.assertRaises(asyncpg.CheckViolationError):
            async with self.connection.transaction():
                await self.connection.execute(statement, *args)

    async def test_selection_is_explicit_and_must_belong_to_the_matching_element(self):
        await self.connection.execute(
            "INSERT INTO shinobi.character_elements(character_id,element_id) VALUES($1,$2)",
            self.character_id,
            self.element_id,
        )
        self.assertIsNone(
            await self.connection.fetchval(
                "SELECT stage_code FROM shinobi.character_elements WHERE character_id=$1 AND element_id=$2",
                self.character_id,
                self.element_id,
            )
        )
        await self.rejected(
            "UPDATE shinobi.character_elements SET stage_code='unknown' WHERE character_id=$1 AND element_id=$2",
            self.character_id,
            self.element_id,
        )
        await self.connection.execute(
            "UPDATE shinobi.character_elements SET stage_code='rank_2' WHERE character_id=$1 AND element_id=$2",
            self.character_id,
            self.element_id,
        )

    async def test_catalog_cannot_remove_selected_stage_but_can_update_its_description(self):
        await self.connection.execute(
            "INSERT INTO shinobi.character_elements(character_id,element_id,stage_code) VALUES($1,$2,'rank_1')",
            self.character_id,
            self.element_id,
        )
        await self.rejected("UPDATE shinobi.elements SET stages='[]'::jsonb WHERE element_id=$1", self.element_id)
        changed = [{**stage, "description": "Уточнённое правило"} for stage in self.stages]
        await self.connection.execute(
            "UPDATE shinobi.elements SET stages=$1::jsonb WHERE element_id=$2", json.dumps(changed), self.element_id
        )
        await self.connection.execute(
            "UPDATE shinobi.character_elements SET stage_code=NULL WHERE character_id=$1 AND element_id=$2",
            self.character_id,
            self.element_id,
        )
        await self.connection.execute(
            "UPDATE shinobi.elements SET stages='[]'::jsonb WHERE element_id=$1", self.element_id
        )

    async def test_duplicate_stage_codes_and_malformed_fields_are_rejected(self):
        for stages in (
            [self.stages[0], self.stages[0]],
            [{"code": "bad", "name": "Bad"}],
            [{**self.stages[0], "aliases": [1]}],
            {},
        ):
            with self.subTest(stages=stages):
                await self.rejected(
                    "UPDATE shinobi.elements SET stages=$1::jsonb WHERE element_id=$2",
                    json.dumps(stages),
                    self.element_id,
                )

    async def test_dojutsu_is_a_kekkei_genkai_even_for_direct_database_writes(self):
        await self.rejected("UPDATE shinobi.elements SET kind='basic_element' WHERE element_id=$1", self.element_id)
