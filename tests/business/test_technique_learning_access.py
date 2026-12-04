"""Universal chakra controls do not grant or require elemental affinities."""

import unittest

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.database import models as db
from sw_bot.modules.catalogs.technique_access import require_access
from tests.business.test_catalog_batch import CatalogFixture


class TechniqueLearningAccessTests(CatalogFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        with self.manager.engine.begin() as connection:
            for identifier, (code, name, kind) in enumerate(
                (
                    ("simple", "Простая чакра", "simple_chakra"),
                    ("yin", "Инь", "yin"),
                    ("yang", "Ян", "yang"),
                    ("fire", "Катон", "basic_element"),
                    ("wood", "Мокутон", "kekkei_genkai"),
                ),
                1,
            ):
                connection.execute(sa.insert(db.Element).values(element_id=identifier, code=code, name=name, kind=kind))
                connection.execute(
                    sa.insert(db.StatType).values(
                        stat_type_id=identifier,
                        code=code + "_control",
                        name=name,
                        kind="chakra_control",
                        sort_order=identifier,
                        element_id=identifier,
                    )
                )
                connection.execute(
                    sa.insert(db.CombatTechnique).values(
                        combat_technique_id=identifier,
                        name="Техника " + name,
                        rank="C",
                        chakra_control_stat_id=identifier,
                        access_reviewed=True,
                    )
                )

    def character(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.Character).values(
                    character_id=10, user_id=1, name="Куро", village_id=1, status="active", is_active=True
                )
            )

    async def test_universal_controls_are_available_without_element_acquisitions(self):
        self.character()
        async with self.manager.transaction() as connection:
            for identifier in (1, 2, 3):
                with self.subTest(technique_id=identifier):
                    await require_access(connection, identifier, 10)

    async def test_player_catalog_shows_universal_controls_but_hides_unowned_affinities(self):
        self.character()
        entries = await self.services.catalogs.search_entries(telegram_id=101, kind="combat")
        self.assertEqual({entry["combat_technique_id"] for entry in entries}, {1, 2, 3})

    async def test_element_and_genome_controls_still_require_acquisition(self):
        self.character()
        async with self.manager.transaction() as connection:
            for identifier, name in ((4, "Катон"), (5, "Мокутон")):
                with self.subTest(name=name), self.assertRaises(ApplicationValidationError) as error:
                    await require_access(connection, identifier, 10)
                self.assertIn("Техника " + name, error.exception.public_message)
                self.assertIn(name, error.exception.public_message)
            await connection.execute(
                sa.insert(db.CharacterElement).values(character_id=10, element_id=4, grant_type="import")
            )
            await require_access(connection, 4, 10)

    async def test_universal_control_does_not_bypass_an_explicit_element_requirement(self):
        self.character()
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.CombatTechnique)
                .where(db.CombatTechnique.combat_technique_id == 3)
                .values(required_element_id=4)
            )
        async with self.manager.transaction() as connection:
            with self.assertRaises(ApplicationValidationError) as error:
                await require_access(connection, 3, 10)
            self.assertIn("Катон", error.exception.public_message)

    async def import_card(self, technique_id):
        request, card = await self.prepared()
        snapshot = card.snapshot
        snapshot["inventory"] = []
        snapshot["techniques"] = [
            {
                "kind": "combat",
                "name": "Техника " + {3: "Ян", 4: "Катон"}[technique_id],
                "status": "known",
                "training_posts": 0,
            }
        ]
        await self.services.moderation.save_review_draft(
            telegram_id=102, request_id=request.request_id, snapshot=snapshot, expected_version=card.version
        )
        return await self.services.moderation.get_review_card(telegram_id=102, request_id=request.request_id)

    async def test_initial_import_with_yang_control_can_be_approved(self):
        card = await self.import_card(3)
        self.assertTrue(card.can_approve, card.issues)
        await self.services.moderation.approve_request(
            telegram_id=102, request_id=card.request.request_id, expected_version=card.version
        )
        with self.manager.engine.connect() as connection:
            self.assertEqual(
                connection.execute(sa.select(sa.func.count()).select_from(db.CharacterCombatTechnique)).scalar_one(), 1
            )
            self.assertEqual(
                connection.execute(sa.select(sa.func.count()).select_from(db.CharacterElement)).scalar_one(), 0
            )

    async def test_initial_import_reports_missing_affinity_before_approval(self):
        card = await self.import_card(4)
        self.assertFalse(card.can_approve)
        self.assertTrue(
            any(issue.startswith("techniques.0.name:") and "Катон" in issue for issue in card.issues), card.issues
        )
