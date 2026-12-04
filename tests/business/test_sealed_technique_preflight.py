"""Prepared techniques require a reviewed carrier before the approval transaction."""

import unittest

import sqlalchemy as sa

from sw_bot.database import models as db
from sw_bot.modules.dossiers.contracts import DossierSnapshot
from sw_bot.modules.dossiers.inventory_preflight import validate_inventory_preflight
from tests.business.storage import SqlManager


class SealedTechniquePreflightTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.CombatTechnique).values(
                    combat_technique_id=1, name="Клык ветра", rank="B", technique_type="attack"
                )
            )
        self.snapshot = DossierSnapshot.from_dict(
            {
                "schema_version": 2,
                "profile": {"name": "Куро"},
                "inventory": [
                    {
                        "key": "tanto",
                        "name": "Танто (ЧП)",
                        "quantity": "1",
                        "location": "carried",
                        "sealed_technique": {"technique": {"name": "Клык ветра", "rank": "B"}},
                    }
                ],
            }
        )

    async def issues(self, *, profile=None):
        metadata = {"is_wearable": False, "is_container": profile is not None, "container_profile": profile}
        async with self.manager.transaction() as connection:
            return await validate_inventory_preflight(
                connection,
                self.snapshot,
                {"inventory.0.name": {"create_new": True, "metadata": metadata}},
                {"inventory.0.name": None, "inventory.0.sealed_technique.technique": 1},
            )

    async def test_new_weapon_without_storage_has_a_named_blocker(self):
        issues = await self.issues()
        self.assertTrue(
            any(
                issue.startswith("inventory.0.sealed_technique.is_artisan_prepared:") and "Танто" in issue
                for issue in issues
            ),
            issues,
        )

    async def test_eligible_scroll_accepts_prepared_technique(self):
        self.assertEqual(
            await self.issues(
                profile={"storage_kind": "sealing", "allows_techniques": True, "max_technique_rank": "B"}
            ),
            [],
        )

    async def test_artisan_fuinjutsu_seal_needs_no_generic_weapon_container(self):
        payload = self.snapshot.to_dict()
        payload["inventory"][0]["sealed_technique"].update(
            is_artisan_prepared=True,
            sealed_by="Моеру (Нин=3)",
            sealing_technique={"name": "Запечатывание атакующих техник", "rank": "B"},
        )
        self.snapshot = DossierSnapshot.from_dict(payload)
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.CombatTechnique).values(
                    combat_technique_id=2, name="Запечатывание атакующих техник", rank="B", technique_type="support"
                )
            )
        async with self.manager.transaction() as connection:
            issues = await validate_inventory_preflight(
                connection,
                self.snapshot,
                {"inventory.0.name": {"create_new": True, "metadata": {"is_container": False, "is_wearable": False}}},
                {
                    "inventory.0.name": None,
                    "inventory.0.sealed_technique.technique": 1,
                    "inventory.0.sealed_technique.sealing_technique": 2,
                },
            )
        self.assertEqual(issues, [])

    async def test_artisan_seal_still_requires_a_distinct_sufficient_operation(self):
        payload = self.snapshot.to_dict()
        payload["inventory"][0]["sealed_technique"].update(is_artisan_prepared=True, sealed_by="Моеру (Нин=3)")
        self.snapshot = DossierSnapshot.from_dict(payload)
        from sw_bot.modules.dossiers.contracts import validate_snapshot

        issues = validate_snapshot(self.snapshot, for_approval=True)
        self.assertTrue(any(row.path == "inventory.0.sealed_technique.sealing_technique" for row in issues))

    async def test_rank_and_specialization_limits_are_checked(self):
        for profile in (
            {"storage_kind": "sealing", "allows_techniques": True, "max_technique_rank": "C"},
            {
                "storage_kind": "sealing",
                "allows_techniques": True,
                "max_technique_rank": "B",
                "technique_specialization": "defense",
            },
        ):
            with self.subTest(profile=profile):
                self.assertTrue(await self.issues(profile=profile))
