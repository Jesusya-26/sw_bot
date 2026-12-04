"""Social technique clan and character access apply to every acquisition and catalog projection."""

import unittest

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.application.identity import Actor
from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.modules.catalogs.service import CatalogService
from sw_bot.modules.catalogs.technique_access import require_access, visible_entries
from sw_bot.modules.characters.dossier_projection import DossierProjection
from sw_bot.modules.workflow.apply import preview_effects
from tests.business.storage import SqlManager


class SocialTechniqueAccessTests(unittest.IsolatedAsyncioTestCase):
    """Use existing SQLite transactions to exercise visibility and persisted grants."""

    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.owner = Actor(1, False, False, frozenset())
        self.clan_member = Actor(2, False, False, frozenset())
        self.outsider = Actor(3, False, False, frozenset())
        self.outside_admin = Actor(4, False, False, frozenset({72}))
        self.village_admin = Actor(3, False, False, frozenset({71}))
        self.superadmin = Actor(3, False, True, frozenset())
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(db.Village).values(village_id=71, code="home", name="Коноха"))
            connection.execute(sa.insert(db.Village).values(village_id=72, code="other", name="Кири"))
            connection.execute(sa.insert(db.TelegramUser).values(user_id=4, telegram_id=104))
            connection.execute(sa.insert(db.Clan).values(clan_id=61, name="Клан", village_id=71))
            for user, name in [(1, "Владелец"), (2, "Соклановец"), (3, "Гость")]:
                connection.execute(sa.insert(db.TelegramUser).values(user_id=user, telegram_id=100 + user))
                connection.execute(
                    sa.insert(db.Character).values(
                        character_id=10 + user,
                        user_id=user,
                        name=name,
                        status="active",
                        clan_id=61 if user != 3 else None,
                        village_id=71 if user != 3 else 72,
                    )
                )

    async def _seed(self, connection):
        """Create public, clan-only, personal and pending definitions."""
        for identifier, fields in [
            (1, {}),
            (2, {"clan_id": 61}),
            (3, {"owner_character_id": 11}),
            (4, {"owner_character_id": 11, "clan_id": 61}),
            (5, {"owner_character_id": 11, "access_reviewed": False}),
            (6, {"owner_character_id": 13, "clan_id": 61}),
        ]:
            await connection.execute(
                sa.insert(db.SocialTechnique).values(
                    social_technique_id=identifier, name=f"Техника {identifier}", **fields
                )
            )

    async def test_catalog_scope_intersects_clan_and_owner_and_hides_unreviewed(self):
        async with self.manager.transaction() as connection:
            await self._seed(connection)
            rows = list((await connection.execute(sa.select(db.SocialTechnique))).mappings())
            for actor, expected in [
                (self.owner, {1, 2, 3, 4}),
                (self.clan_member, {1, 2}),
                (self.outsider, {1}),
                (self.village_admin, {1, 2, 3, 4, 6}),
                (self.superadmin, {1, 2, 3, 4, 5, 6}),
            ]:
                visible = await visible_entries(connection, actor, rows, kind="social")
                self.assertEqual(expected, {row["social_technique_id"] for row in visible})

    async def test_direct_grant_denies_private_and_unreviewed_techniques(self):
        async with self.manager.transaction() as connection:
            await self._seed(connection)
            grant = {"kind": "technique", "action": "grant", "technique_kind": "social"}
            for technique, recipient in [(3, 12), (6, 13), (5, 11)]:
                effect = {**grant, "social_technique_id": technique, "character_id": recipient}
                with self.assertRaises(ApplicationValidationError):
                    await preview_effects(connection, self.superadmin, [effect])
            with self.assertRaises(ApplicationValidationError) as unavailable:
                await preview_effects(
                    connection, self.outside_admin, [{**grant, "social_technique_id": 3, "character_id": 13}]
                )
            self.assertNotIn("Техника 3", unavailable.exception.public_message)
            await require_access(connection, 4, 11, kind="social")
            await require_access(connection, 5, 11, kind="social", allow_unreviewed=True)

    async def test_catalog_search_exact_lookup_direct_id_and_draft_views_share_visibility(self):
        async with self.manager.transaction() as connection:
            await self._seed(connection)
        service = CatalogService(OperationFactory(self.manager), None)
        rows = await service.search_entries(telegram_id=103, kind="social")
        self.assertEqual([1], [row["social_technique_id"] for row in rows])
        self.assertEqual([], await service.resolve_reference(telegram_id=103, kind="social", reference="Техника 3"))
        with self.assertRaises(ApplicationValidationError):
            await service.get_entry(telegram_id=103, kind="social", entry_id=3)
        owner_row = await service.get_entry(telegram_id=101, kind="social", entry_id=3)
        self.assertEqual(11, owner_row["owner_character_id"])
        for telegram_id, expected in [(101, ["found", "missing"]), (103, ["missing", "missing"])]:
            views = await service.resolve_technique_views(
                telegram_id=telegram_id,
                techniques=[{"kind": "social", "name": name} for name in ("Техника 3", "Техника 5")],
            )
            self.assertEqual(expected, [view["catalog_status"] for view in views])

    async def test_linked_dossier_techniques_follow_catalog_visibility(self):
        async with self.manager.transaction() as connection:
            await self._seed(connection)
            for identifier in (1, 2, 3, 5):
                await connection.execute(
                    sa.insert(db.CharacterSocialTechnique).values(character_id=11, social_technique_id=identifier)
                )
            target = {"character_id": 11}
            for actor, expected in [(self.owner, {1, 2, 3}), (self.outsider, {1}), (self.superadmin, {1, 2, 3, 5})]:
                view = await DossierProjection(connection, actor, target).build(("techniques",))
                self.assertEqual(expected, {row["social_technique_id"] for row in view["techniques"]["social"]})
