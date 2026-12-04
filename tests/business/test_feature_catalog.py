"""Exercise reusable definitions, assignment history and the catalog role boundary."""

import unittest

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.modules.catalogs.admin_service import CatalogAdministrationService
from sw_bot.modules.characters.queries import CharacterReadService
from sw_bot.modules.workflow.dossier_changes import DossierChangeService
from sw_bot.modules.workflow.service import WorkflowService
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business.storage import SqlManager


class FeatureCatalogTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store = SqlManager()
        self.addCleanup(self.store.engine.dispose)
        operations = OperationFactory(self.store)
        self.catalog = CatalogAdministrationService(operations)
        self.characters = CharacterReadService(operations)
        self.changes = DossierChangeService(operations)
        self.workflow = WorkflowService(operations)
        self.fields = {"name": "Шрам", "description": "след зажившей травмы", "feature_type": "injury"}
        with self.store.engine.begin() as connection:
            connection.execute(
                sa.insert(db.TelegramUser),
                [
                    {"user_id": 1, "telegram_id": 101, "is_superadmin": True},
                    {"user_id": 2, "telegram_id": 102, "is_superadmin": False},
                    {"user_id": 3, "telegram_id": 103, "is_superadmin": False},
                ],
            )
            connection.execute(sa.insert(db.Village).values(village_id=7, code="leaf", name="Коноха"))
            connection.execute(sa.insert(db.VillageAdmin).values(user_id=2, village_id=7))
            connection.execute(
                sa.insert(db.Character),
                [
                    {"character_id": 12, "user_id": 2, "name": "Шираюки Бенико", "status": "active", "village_id": 7},
                    {"character_id": 13, "user_id": 3, "name": "Куби Номи", "status": "active", "village_id": 7},
                ],
            )

    async def save(self, *, draft=None, members=(), fields=None, telegram_id=101):
        return await self.catalog.save_feature(
            telegram_id=telegram_id,
            definition_id=int(draft["definition_id"]) if draft else None,
            revision=draft["revision"] if draft else None,
            fields=fields or self.fields,
            character_ids=members,
        )

    async def test_empty_definition_multiple_assignments_edit_and_delete(self):
        empty = await self.save()
        self.assertEqual([], empty["characters"])
        self.assertEqual("След зажившей травмы", empty["description"])
        matches = await self.catalog.search_feature_characters(telegram_id=101, query="БЕНИКО")
        self.assertEqual(
            [("12", "Шираюки Бенико", "Коноха")],
            [(row["character_id"], row["name"], row["village"]) for row in matches],
        )
        assigned = await self.save(draft=empty, members=[12, 12, 13])
        self.assertEqual({"12", "13"}, {row["character_id"] for row in assigned["characters"]})
        listing = await self.catalog.list_features(telegram_id=101, query="ШРАМ", feature_type="injury", offset=0)
        self.assertEqual(2, listing["entries"][0]["usage_count"])

        revised = await self.save(draft=assigned, members=[13], fields={**self.fields, "name": "Старый шрам"})
        removed = await self.characters.get_dossier(telegram_id=102, character_id=12, sections=("features",))
        retained = await self.characters.get_dossier(telegram_id=103, character_id=13, sections=("features",))
        self.assertEqual([], removed.sections["features"])
        self.assertEqual(["Старый шрам"], [row["name"] for row in retained.sections["features"]])

        await self.catalog.delete_feature(
            telegram_id=101, definition_id=int(revised["definition_id"]), revision=revised["revision"]
        )
        after = await self.characters.get_dossier(telegram_id=103, character_id=13, sections=("features",))
        self.assertEqual([], after.sections["features"])
        with self.store.engine.connect() as connection:
            history = connection.execute(sa.select(db.CharacterFeature.is_active, db.CharacterFeature.removed_at)).all()
            self.assertEqual(2, len(history))
            self.assertTrue(all(not row.is_active and row.removed_at for row in history))
            self.assertEqual(4, connection.scalar(sa.select(sa.func.count()).select_from(db.CatalogChange)))

    async def test_permissions_conflicts_and_failed_assignments(self):
        first = await self.save()
        with self.assertRaises(AccessDeniedError):
            await self.catalog.list_features(telegram_id=102, query="", feature_type=None, offset=0)
        with self.assertRaises(AccessDeniedError):
            await self.save(telegram_id=102, draft=first, members=[12])
        with self.assertRaises(ApplicationValidationError):
            await self.save(draft=first, members=[12, 999])
        self.assertEqual(
            first, await self.catalog.get_feature(telegram_id=101, definition_id=int(first["definition_id"]))
        )

        await self.save(draft=first, members=[12])
        with self.assertRaises(ConflictError):
            await self.save(draft=first, members=[13])
        with self.assertRaises(ConflictError):
            await self.catalog.delete_feature(
                telegram_id=101, definition_id=int(first["definition_id"]), revision=first["revision"]
            )

    async def test_approved_personal_variant_detaches_from_the_reusable_feature(self):
        original = await self.save(members=[12, 13])
        with self.store.engine.connect() as connection:
            feature_id = connection.scalar(
                sa.select(db.CharacterFeature.feature_id).where(db.CharacterFeature.character_id == 12)
            )
        request = await self.changes.submit_change(
            telegram_id=102,
            character_id=12,
            reason="Личное изменение",
            effects=[
                {
                    "kind": "feature",
                    "character_id": 12,
                    "action": "update",
                    "feature_id": feature_id,
                    "name": "Шрам Бенико",
                }
            ],
        )
        await self.workflow.approve_request(telegram_id=101, request_id=request.request_id)
        current = await self.catalog.get_feature(telegram_id=101, definition_id=int(original["definition_id"]))
        self.assertEqual(["13"], [row["character_id"] for row in current["characters"]])
        await self.save(draft=current, members=[13], fields={**self.fields, "name": "Общий шрам"})
        dossier = await self.characters.get_dossier(telegram_id=102, character_id=12, sections=("features",))
        self.assertEqual(["Шрам Бенико"], [row["name"] for row in dossier.sections["features"]])
