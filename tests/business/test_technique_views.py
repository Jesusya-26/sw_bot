"""Catalogue presentation lookup must be exact, explicit and read only."""

import unittest
from copy import deepcopy
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.sql.functions import count

from sw_bot.application.errors import BlockedActorError, UnknownActorError
from sw_bot.application.operations import OperationFactory
from sw_bot.database.models import Character, CharacterCombatTechnique, CombatTechnique, TelegramUser
from sw_bot.modules.catalogs.service import CatalogService
from sw_bot.modules.characters.queries import CharacterReadService
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business.storage import SqlManager


class TechniqueViewTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(TelegramUser).values(telegram_id=101))
        self.service = CatalogService(OperationFactory(self.manager), None)

    def insert_techniques(self, *values):
        with self.manager.engine.begin() as connection:
            for value in values:
                connection.execute(sa.insert(CombatTechnique).values(access_reviewed=True, **value))

    async def test_normalized_name_enriches_without_changing_submitted_values(self):
        self.insert_techniques(
            {
                "name": "Огненный полёт",
                "rank": "B",
                "technique_type": "attack",
                "description": "Полное описание из справочника.",
                "chakra_control_required": "3.5",
                "activation_chakra_cost": "20",
                "maintenance_chakra_cost": "5",
                "maintenance_enabled": True,
            }
        )
        submitted = [{"kind": "combat", "name": "  ОГНЕННЫЙ\n ПОЛЕТ  ", "rank": "В", "description": "Текст досье."}]
        before = deepcopy(submitted)
        views = await self.service.resolve_technique_views(telegram_id=101, techniques=submitted)
        self.assertEqual(before, submitted)
        self.assertEqual("found", views[0]["catalog_status"])
        self.assertEqual("Полное описание из справочника.", views[0]["description"])
        entry = views[0]["catalog_entry"]
        self.assertEqual("Полное описание из справочника.", entry["description"])
        self.assertEqual("attack", entry["technique_type"])
        self.assertEqual(Decimal("3.5"), entry["chakra_control_required"])
        self.assertEqual(Decimal("10"), entry["activation_chakra_cost"])
        self.assertEqual(Decimal("5"), entry["maintenance_chakra_cost"])
        views[0]["name"] = "Другой текст"
        self.assertEqual(before, submitted)

    async def test_unique_exact_name_replaces_the_draft_rank_but_never_matches_a_substring(self):
        self.insert_techniques({"name": "Вспышка", "rank": "B"}, {"name": "Вспышка света", "rank": "C"})
        views = await self.service.resolve_technique_views(
            telegram_id=101,
            techniques=[
                {"kind": "combat", "name": "Вспышка", "rank": "C"},
                {"kind": "combat", "name": "Вспы"},
            ],
        )
        self.assertEqual(["found", "missing"], [view["catalog_status"] for view in views])
        self.assertEqual("B", views[0]["rank"])
        self.assertEqual(10, views[0]["activation_chakra_cost"])
        self.assertNotIn("catalog_entry", views[1])

    async def test_duplicate_names_require_explicit_selection_even_if_the_source_rank_matches_one(self):
        self.insert_techniques(
            {"name": "Вспышка", "rank": "B"},
            {"name": "Вспышка", "rank": "C"},
            {"name": "Дубликат", "rank": "B"},
            {"name": "Дубликат", "rank": "B"},
        )
        views = await self.service.resolve_technique_views(
            telegram_id=101,
            techniques=[
                {"kind": "combat", "name": "Вспышка"},
                {"kind": "combat", "name": "Вспышка", "rank": "C"},
                {"kind": "combat", "name": "Дубликат", "rank": "B"},
            ],
        )
        self.assertEqual(["ambiguous", "ambiguous", "ambiguous"], [view["catalog_status"] for view in views])
        self.assertTrue(all("catalog_entry" not in view for view in views))
        self.assertEqual("C", views[1]["rank"])

    async def test_lookup_does_not_create_records_for_missing_techniques(self):
        submitted = [{"kind": "social", "name": "Пример"}, {"kind": "combat", "name": "Нет в базе"}]
        views = await self.service.resolve_technique_views(telegram_id=101, techniques=submitted)
        self.assertEqual("missing", views[0]["catalog_status"])
        self.assertEqual("missing", views[1]["catalog_status"])
        with self.manager.engine.connect() as connection:
            self.assertEqual(0, connection.scalar(sa.select(count()).select_from(CombatTechnique)))

    async def test_lookup_requires_an_existing_actor(self):
        with self.assertRaises(UnknownActorError):
            await self.service.resolve_technique_views(telegram_id=999, techniques=[])

    async def test_blocked_user_cannot_use_catalogue_presentation_lookup(self):
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(TelegramUser).values(is_blocked=True))
        with self.assertRaises(BlockedActorError):
            await self.service.resolve_technique_views(telegram_id=101, techniques=[])

    async def test_accepted_character_uses_linked_entry_even_if_names_are_ambiguous(self):
        self.insert_techniques(
            {"combat_technique_id": 21, "name": "Вспышка", "rank": "B", "description": "Нужная техника."},
            {"combat_technique_id": 22, "name": "Вспышка", "rank": "B", "description": "Чужое определение."},
        )
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(TelegramUser).values(telegram_id=102))
            connection.execute(sa.insert(Character).values(character_id=11, user_id=1, name="Первый"))
            connection.execute(sa.insert(CharacterCombatTechnique).values(character_id=11, combat_technique_id=21))
        service = CharacterReadService(OperationFactory(self.manager))
        dossier = await service.get_dossier(telegram_id=101, character_id=11)
        technique = dossier.sections["techniques"]["combat"][0]
        self.assertEqual("found", technique["catalog_status"])
        self.assertEqual("Нужная техника.", technique["catalog_entry"]["description"])
        self.assertIsNone(technique["catalog_entry"]["maintenance_chakra_cost"])
        with self.assertRaises(AccessDeniedError):
            await service.get_dossier(telegram_id=102, character_id=11)
