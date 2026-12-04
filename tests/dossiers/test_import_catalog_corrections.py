"""Regression coverage for literal wear markers and authoritative catalog matches."""

import unittest

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.database.models import CombatTechnique, SocialTechnique
from sw_bot.modules.catalogs.service import resolve
from sw_bot.modules.dossiers.parser import parse_dossier
from tests.business.storage import SqlManager


class WornMarkerTests(unittest.TestCase):
    def test_marker_before_or_after_quantity_is_not_a_catalog_name(self):
        for source in ("Респиратор (надето) ×1 (1)", "Респиратор ×1 (1) (НАДЕТО)"):
            with self.subTest(source=source):
                item = parse_dossier(f"Имя: Тест\nИнвентарь\nС собой:\n• {source}").candidates[0].inventory[0]
                self.assertEqual(item["name"], "Респиратор")
                self.assertEqual(item["quantity"], "1")
                self.assertEqual(item["location"], "equipped")

    def test_marker_does_not_detach_nested_cargo(self):
        items = (
            parse_dossier("Имя: Тест\nИнвентарь\nС собой:\n• Рюкзак ×1\nВ рюкзаке (1/30):\n• Очки (надето) ×1")
            .candidates[0]
            .inventory
        )
        self.assertEqual(items[1]["parent_key"], items[0]["key"])
        self.assertIsNone(items[1]["location"])


class TechniqueMatchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)

    async def test_single_name_uses_catalog_even_when_source_facts_differ(self):
        async with self.manager.transaction() as connection:
            for kind, model, key in (
                ("combat", CombatTechnique, "combat_technique_id"),
                ("social", SocialTechnique, "social_technique_id"),
            ):
                identifier = (
                    await connection.execute(
                        sa.insert(model)
                        .values(name="Точное имя", description="Определение каталога")
                        .returning(getattr(model, key))
                    )
                ).scalar_one()
                self.assertEqual(
                    await resolve(
                        connection,
                        kind,
                        "Точное имя",
                        "techniques.0.name",
                        {},
                        metadata={"description": "Другой исходник"},
                    ),
                    identifier,
                )

    async def test_duplicate_name_remains_ambiguous(self):
        async with self.manager.transaction() as connection:
            await connection.execute(
                sa.insert(CombatTechnique), [{"name": "Дубль", "rank": "C"}, {"name": "Дубль", "rank": "B"}]
            )
            with self.assertRaises(ApplicationValidationError):
                await resolve(connection, "combat", "Дубль", "techniques.0.name", {}, metadata={"rank": "C"})

    async def test_old_new_entry_proposal_does_not_duplicate_a_single_technique(self):
        async with self.manager.transaction() as connection:
            identifier = (
                await connection.execute(
                    sa.insert(CombatTechnique)
                    .values(name="Уже существует")
                    .returning(CombatTechnique.combat_technique_id)
                )
            ).scalar_one()
            actual = await resolve(
                connection,
                "combat",
                "Уже существует",
                "techniques.0.name",
                {
                    "techniques.0.name": {
                        "create_new": True,
                        "metadata": {"rank": "C", "description": "Из старого черновика"},
                    }
                },
            )
            self.assertEqual(actual, identifier)
