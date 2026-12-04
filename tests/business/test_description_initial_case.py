"""New materialized records normalize prose without rewriting review snapshots."""

import unittest
from copy import deepcopy

import sqlalchemy as sa

from sw_bot.database import models as db
from sw_bot.modules.catalogs.service import resolve
from sw_bot.modules.dossiers.approval import ImportContext, _import_progression
from tests.business.storage import SqlManager


class DescriptionInitialCaseTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)

    async def test_new_confirmed_technique_descriptions_start_uppercase(self):
        description = "  «ёж использует НИН и API»."
        for kind, model in (("combat", db.CombatTechnique), ("social", db.SocialTechnique)):
            resolution = {"techniques.0.name": {"create_new": True, "metadata": {"description": description}}}
            if kind == "social":
                resolution["techniques.0.name"]["metadata"]["is_basic"] = False
            before = deepcopy(resolution)
            async with self.manager.transaction() as connection:
                await resolve(connection, kind, "Новое умение", "techniques.0.name", resolution, create=True)
                stored = (await connection.execute(sa.select(model.description))).scalar_one()
            self.assertEqual(stored, "«Ёж использует НИН и API».")
            self.assertEqual(resolution, before)

    async def test_initial_feature_materialization_preserves_review_snapshot(self):
        snapshot = {
            "stats": [],
            "classes": [],
            "elements": [],
            "reputations": [],
            "features": [
                {
                    "key": "gift",
                    "name": "Дар",
                    "feature_type": "unique_talent",
                    "is_active": True,
                    "description": "  «ёж использует НИН и API».",
                }
            ],
        }
        before = deepcopy(snapshot)
        async with self.manager.transaction() as connection:
            await _import_progression(ImportContext(connection, 1, 1, {}), snapshot)
            stored = (await connection.execute(sa.select(db.CharacterFeature.description))).scalar_one()
        self.assertEqual(stored, "«Ёж использует НИН и API».")
        self.assertEqual(snapshot, before)
