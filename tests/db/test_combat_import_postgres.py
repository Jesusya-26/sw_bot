"""Exercise the import and access triggers in a rolled-back local transaction."""

import copy
import os
import unittest
from pathlib import Path
from uuid import uuid4

import sqlalchemy as sa
import yaml
from sqlalchemy.ext.asyncio import create_async_engine

from sw_bot.database.config import MultipleDBsConfig
from sw_bot.database.models import Character, CharacterCombatTechnique, Clan, CombatTechnique, TelegramUser
from sw_bot.modules.catalogs.combat_import import import_combat_bundle, load_combat_bundle
from sw_bot.modules.catalogs.import_contract import digest

CONFIG = os.environ.get("SW_COMBAT_TEST_CONFIG")
ROOT = Path(__file__).parents[2]


@unittest.skipUnless(CONFIG, "requires migrated PostgreSQL configuration")
@unittest.skipUnless(
    (ROOT / "data/catalogs/combat-techniques/normalized.json").is_file(), "requires the local combat catalog"
)
class CombatImportPostgresTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from sqlalchemy import URL

        database = MultipleDBsConfig(**yaml.safe_load(Path(CONFIG).read_text(encoding="utf-8"))["db"]).master
        url = URL.create(
            "postgresql+asyncpg",
            username=database.user,
            password=database.password.get_secret_value(),
            host=database.host,
            port=database.port,
            database=database.database,
        )
        self.engine = create_async_engine(url)
        self.addAsyncCleanup(self.engine.dispose)
        self.connection = await self.engine.connect()
        self.addAsyncCleanup(self.connection.close)
        transaction = await self.connection.begin()
        self.addAsyncCleanup(transaction.rollback)
        bundle = load_combat_bundle(ROOT / "data/catalogs/combat-techniques/normalized.json")
        # A unique source identity and name prevent interference with actual catalog imports.
        self.bundle = copy.deepcopy(bundle)
        self.bundle["entries"] = self.bundle["entries"][:1]
        entry = self.bundle["entries"][0]
        entry["source_key"] = f"test_{uuid4().hex}"
        entry["fields"]["name"] = f"Import {uuid4().hex}"
        self.bundle["source"]["occurrence_count"] = len(entry["source_occurrences"])

    async def test_import_is_idempotent_and_changed_target_requires_pinned_review(self):
        first = await import_combat_bundle(self.connection, self.bundle, apply=True)
        self.assertEqual({"create": 1}, first["summary"])
        target_id = first["entries"][0]["combat_technique_id"]
        again = await import_combat_bundle(self.connection, self.bundle, apply=True)
        self.assertEqual({"unchanged": 1}, again["summary"])
        await self.connection.execute(
            sa.update(CombatTechnique)
            .where(CombatTechnique.combat_technique_id == target_id)
            .values(description="Existing description")
        )
        preview = await import_combat_bundle(self.connection, self.bundle)
        self.assertEqual({"conflict": 1}, preview["summary"])
        current = preview["entries"][0]["matches"][0]["fields"]
        decisions = {
            "bundle_sha256": digest(self.bundle),
            "reviewed": True,
            "updates": {
                self.bundle["entries"][0]["source_key"]: {"target_id": target_id, "target_sha256": digest(current)}
            },
        }
        updated = await import_combat_bundle(self.connection, self.bundle, apply=True, decisions=decisions)
        self.assertEqual({"update": 1}, updated["summary"])
        self.assertEqual(target_id, updated["entries"][0]["combat_technique_id"])

    async def test_custom_zero_cost_survives_insert_and_override_reset(self):
        fields = self.bundle["entries"][0]["fields"]
        fields.update(activation_cost_override=0, activation_chakra_cost=0)
        result = await import_combat_bundle(self.connection, self.bundle, apply=True)
        identifier = result["entries"][0]["combat_technique_id"]
        row = (
            (
                await self.connection.execute(
                    sa.select(CombatTechnique).where(CombatTechnique.combat_technique_id == identifier)
                )
            )
            .mappings()
            .one()
        )
        self.assertEqual(0, row["activation_chakra_cost"])
        await self.connection.execute(
            sa.update(CombatTechnique)
            .where(CombatTechnique.combat_technique_id == identifier)
            .values(activation_cost_override=None)
        )
        cost = (
            await self.connection.execute(
                sa.select(CombatTechnique.activation_chakra_cost).where(
                    CombatTechnique.combat_technique_id == identifier
                )
            )
        ).scalar_one()
        self.assertEqual(20, cost)

    async def test_unbound_character_restriction_is_deferred_without_creating_public_record(self):
        self.bundle["entries"][0]["references"]["character_key"] = "future-character"
        result = await import_combat_bundle(self.connection, self.bundle, apply=True)
        self.assertEqual({"deferred": 1}, result["summary"])
        count = (
            await self.connection.execute(
                sa.select(sa.func.count())
                .select_from(CombatTechnique)
                .where(CombatTechnique.name == self.bundle["entries"][0]["fields"]["name"])
            )
        ).scalar_one()
        self.assertEqual(0, count)

    async def test_imported_alias_resolves_to_the_same_catalog_identity(self):
        from sw_bot.modules.catalogs.service import lookup

        alias = f"Alias {uuid4().hex}"
        self.bundle["entries"][0]["aliases"] = [alias]
        imported = await import_combat_bundle(self.connection, self.bundle, apply=True)
        matches = await lookup(self.connection, "combat", alias)
        self.assertEqual(
            [imported["entries"][0]["combat_technique_id"]], [row["combat_technique_id"] for row in matches]
        )

    async def test_database_grant_requires_both_clan_and_owner_links(self):
        clans = [
            (
                await self.connection.execute(
                    sa.insert(Clan).values(name=f"Clan {uuid4().hex}").returning(Clan.clan_id)
                )
            ).scalar_one()
            for _ in range(2)
        ]
        characters = []
        for _ in range(2):
            user = (
                await self.connection.execute(
                    sa.insert(TelegramUser)
                    .values(telegram_id=int(uuid4().hex[:12], 16))
                    .returning(TelegramUser.user_id)
                )
            ).scalar_one()
            character = (
                await self.connection.execute(
                    sa.insert(Character)
                    .values(user_id=user, name=f"Character {uuid4().hex}", clan_id=clans[0])
                    .returning(Character.character_id)
                )
            ).scalar_one()
            characters.append(character)
        owner, other = characters
        cases = [
            ({}, other, True),
            ({"clan_id": clans[0]}, other, True),
            ({"clan_id": clans[1]}, owner, False),
            ({"owner_character_id": owner}, other, False),
            ({"owner_character_id": owner, "clan_id": clans[0]}, owner, True),
            ({"owner_character_id": owner, "clan_id": clans[1]}, owner, False),
            ({"owner_character_id": owner, "clan_id": clans[0]}, other, False),
        ]
        for restrictions, recipient, expected in cases:
            identifier = (
                await self.connection.execute(
                    sa.insert(CombatTechnique)
                    .values(name=f"Restricted {uuid4().hex}", rank="E", **restrictions)
                    .returning(CombatTechnique.combat_technique_id)
                )
            ).scalar_one()
            statement = sa.insert(CharacterCombatTechnique).values(
                character_id=recipient, combat_technique_id=identifier
            )
            with self.subTest(restrictions=restrictions, recipient=recipient):
                if expected:
                    await self.connection.execute(statement)
                else:
                    with self.assertRaises(sa.exc.IntegrityError):
                        async with self.connection.begin_nested():
                            await self.connection.execute(statement)

    async def test_published_technique_cannot_silently_defer_a_new_personal_restriction(self):
        await import_combat_bundle(self.connection, self.bundle, apply=True)
        self.bundle["entries"][0]["references"]["character_key"] = "future-owner"
        with self.assertRaises(ValueError):
            await import_combat_bundle(self.connection, self.bundle, apply=True)
