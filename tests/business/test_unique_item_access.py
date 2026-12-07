"""Private item catalogs follow current village scope and resist direct-ID grants."""

import unittest

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.bootstrap.services import create_services
from sw_bot.database import models as db
from sw_bot.modules.catalogs.service import resolve
from tests.business.documents import MemoryDocumentStore
from tests.business.storage import SqlManager


class UniqueItemAccessTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.services = create_services(self.manager, documents=MemoryDocumentStore())
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.TelegramUser),
                [{"user_id": i, "telegram_id": 100 + i, "is_superadmin": i == 5} for i in range(1, 6)],
            )
            connection.execute(
                sa.insert(db.Village), [{"village_id": i, "name": str(i), "code": str(i)} for i in (1, 2)]
            )
            connection.execute(
                sa.insert(db.Character),
                [
                    {
                        "character_id": i,
                        "user_id": i,
                        "name": str(i),
                        "village_id": 1 if i == 1 else 2,
                        "status": "active",
                    }
                    for i in (1, 2)
                ],
            )
            connection.execute(
                sa.insert(db.VillageAdmin), [{"user_id": 3, "village_id": 1}, {"user_id": 4, "village_id": 2}]
            )
            connection.execute(
                sa.insert(db.ItemTemplate),
                [
                    {
                        "item_template_id": i,
                        "name": "Секрет" if i == 1 else "Заказ",
                        "code": str(i),
                        "catalog_kind": "unique" if i == 1 else "special_order",
                        "owner_user_id": 1 if i == 1 else None,
                        "is_container": False,
                        "weight": 1,
                    }
                    for i in (1, 2)
                ],
            )

    async def test_owner_own_admin_and_root_only(self):
        for telegram_id in (101, 103, 105):
            self.assertEqual(
                (await self.services.catalogs.get_entry(telegram_id=telegram_id, kind="item", entry_id=1))["name"],
                "Секрет",
            )
        for telegram_id in (102, 104):
            with self.assertRaises(ApplicationValidationError):
                await self.services.catalogs.get_entry(telegram_id=telegram_id, kind="item", entry_id=1)
            rows = await self.services.catalogs.search_entries(telegram_id=telegram_id, kind="item")
            self.assertEqual([row["name"] for row in rows], ["Заказ"])
            self.assertEqual(
                await self.services.catalogs.resolve_reference(
                    telegram_id=telegram_id, kind="item", reference="Секрет"
                ),
                [],
            )

    async def test_transfer_revokes_previous_admin(self):
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(db.Character).where(db.Character.character_id == 1).values(village_id=2))
        with self.assertRaises(ApplicationValidationError):
            await self.services.catalogs.get_entry(telegram_id=103, kind="item", entry_id=1)
        self.assertEqual(
            (await self.services.catalogs.get_entry(telegram_id=104, kind="item", entry_id=1))["name"], "Секрет"
        )

    async def test_additional_owner_and_their_reviewer_can_see_and_resolve_unique_item(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.ItemTemplate)
                .where(db.ItemTemplate.item_template_id == 1)
                .values(additional_user_ids=["2"])
            )
        for telegram_id in (102, 104):
            self.assertEqual(
                (await self.services.catalogs.get_entry(telegram_id=telegram_id, kind="item", entry_id=1))["name"],
                "Секрет",
            )
        async with self.manager.transaction() as connection:
            resolved = await resolve(
                connection,
                "item",
                "Секрет",
                "inventory.0.name",
                {"inventory.0.name": {"existing_id": 1}},
                subject_user_id=2,
            )
            self.assertEqual(1, resolved)

    async def test_private_explicit_id_cannot_be_resolved_without_owner_context(self):
        async with self.manager.transaction() as connection:
            with self.assertRaises(ApplicationValidationError):
                await resolve(
                    connection,
                    "item",
                    "Секрет",
                    "inventory.0.name",
                    {"inventory.0.name": {"existing_id": 1}},
                    subject_user_id=2,
                )

    async def test_root_cannot_grant_someone_elses_personal_template(self):
        with self.assertRaises(ApplicationValidationError):
            await self.services.workflow.preview_effects(
                telegram_id=105,
                effects=[
                    {
                        "kind": "inventory",
                        "character_id": 2,
                        "action": "add",
                        "item_template_id": 1,
                        "quantity": "1",
                        "changes": {},
                    }
                ],
            )
