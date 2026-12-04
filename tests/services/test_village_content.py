"""Village members receive safe summaries and paginated content, never dossiers."""

import unittest
from datetime import datetime, timezone

import sqlalchemy as sa

from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.modules.villages.service import VillageService
from sw_bot.shared.errors.common import AccessDeniedError, EntityNotFoundById
from tests.business.storage import SqlManager


class VillageContentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.service = VillageService(OperationFactory(self.manager))
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.TelegramUser),
                [
                    {"user_id": 1, "telegram_id": 101},
                    {"user_id": 2, "telegram_id": 102},
                    {"user_id": 3, "telegram_id": 103, "is_superadmin": True},
                    {"user_id": 4, "telegram_id": 104},
                ],
            )
            connection.execute(
                sa.update(db.TelegramUser).where(db.TelegramUser.user_id == 3).values(is_superadmin=True)
            )
            connection.execute(
                sa.insert(db.Village),
                [
                    {"village_id": 1, "code": "konoha", "name": "Коноха"},
                    {"village_id": 2, "code": "suna", "name": "Суна"},
                ],
            )
            connection.execute(
                sa.insert(db.Character),
                [
                    {
                        "character_id": 11,
                        "user_id": 1,
                        "name": "Own",
                        "village_id": 1,
                        "status": "active",
                        "is_active": False,
                        "biography": "secret",
                    },
                    {
                        "character_id": 12,
                        "user_id": 2,
                        "name": "Peer",
                        "village_id": 1,
                        "status": "active",
                        "is_active": True,
                        "biography": "private dossier",
                    },
                    {
                        "character_id": 13,
                        "user_id": 4,
                        "name": "Archived",
                        "village_id": 1,
                        "status": "archived",
                        "is_active": False,
                        "biography": "history",
                    },
                ],
            )

    async def test_safe_card_counts_active_even_when_unselected_and_unknown_base(self):
        view = await self.service.get_public_card(telegram_id=101, village_id=1)
        self.assertEqual(2, view.data.get("active_characters"))
        self.assertNotIn("farm_count", view.data)
        self.assertNotIn("shinobi_capacity", view.data)
        self.assertNotIn("budget_enabled", view.data)
        self.assertTrue(
            {"budget_ryo", "awareness", "source_storage_key", "source_sha256", "import_digest"}.isdisjoint(view.data)
        )

    async def test_admin_card_includes_counts_and_unconfirmed_budget_is_unknown(self):
        view = await self.service.get_admin_details(telegram_id=103, village_id=1)
        self.assertEqual(2, view.data.get("active_characters"))
        self.assertIsNone(view.data["budget_ryo"])

    async def test_treasury_is_latest_transaction_first(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.VillageBudgetTransaction),
                [
                    {
                        "village_budget_transaction_id": 1,
                        "village_id": 1,
                        "amount_ryo": 1,
                        "balance_before_ryo": 0,
                        "balance_after_ryo": 1,
                        "category": "other",
                        "description": "A first",
                        "created_at": datetime(2026, 1, 1, tzinfo=timezone.utc),
                    },
                    {
                        "village_budget_transaction_id": 2,
                        "village_id": 1,
                        "amount_ryo": 1,
                        "balance_before_ryo": 1,
                        "balance_after_ryo": 2,
                        "category": "other",
                        "description": "Z latest",
                        "created_at": datetime(2026, 1, 2, tzinfo=timezone.utc),
                    },
                ],
            )
        page = await self.service.get_section(telegram_id=103, village_id=1, section="treasury")
        self.assertEqual([2, 1], [item["id"] for item in page["items"]])

    async def test_roster_is_minimal_and_foreign_access_is_denied(self):
        page = await self.service.get_section(telegram_id=101, village_id=1, section="shinobi")
        self.assertEqual([11, 12], [item["id"] for item in page["items"]])
        self.assertTrue(
            all(
                set(item) <= {"kind", "id", "name", "rank_name", "profile_url", "can_open_dossier"}
                for item in page["items"]
            )
        )
        with self.assertRaises(AccessDeniedError):
            await self.service.get_section(telegram_id=101, village_id=2, section="shinobi")
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(db.Character).where(db.Character.character_id == 11).values(village_id=2))
        with self.assertRaises(AccessDeniedError):
            await self.service.get_section(telegram_id=101, village_id=1, section="shinobi")

    async def test_counts_base_plus_all_active_independent_buildings(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.Village).where(db.Village.village_id == 1).values(base_farms=7, base_mines=5)
            )
            connection.execute(
                sa.insert(db.BuildingType),
                [
                    {"building_type_id": 1, "code": "farm", "name": "Ферма"},
                    {"building_type_id": 2, "code": "mine", "name": "Шахта"},
                ],
            )
            connection.execute(
                sa.insert(db.VillageBuilding),
                [
                    {"village_id": 1, "building_type_id": 1, "name": "Active", "status": "active", "is_complex": False},
                    {
                        "village_id": 1,
                        "building_type_id": 1,
                        "name": "Planned",
                        "status": "planned",
                        "is_complex": False,
                    },
                    {"village_id": 1, "building_type_id": 1, "name": "Complex", "status": "active", "is_complex": True},
                    {"village_id": 1, "building_type_id": 2, "name": "Mine", "status": "active", "is_complex": False},
                ],
            )
        card = await self.service.get_admin_details(telegram_id=103, village_id=1)
        self.assertEqual((9, 6, 18), (card.data["farm_count"], card.data["mine_count"], card.data["shinobi_capacity"]))
        self.assertEqual({"farm": 2, "mine": 1}, card.data["building_counts"])

    async def test_building_sections_paginate_without_truncating_after_twenty(self):
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(db.BuildingType).values(building_type_id=1, code="other", name="Другое"))
            connection.execute(
                sa.insert(db.VillageBuilding),
                [
                    {
                        "village_building_id": n,
                        "village_id": 1,
                        "building_type_id": 1,
                        "name": f"Building {n:02}",
                        "status": "active",
                    }
                    for n in range(1, 26)
                ],
            )
        ids, cursor = [], 0
        while True:
            page = await self.service.get_section(
                telegram_id=103, village_id=1, section="buildings", cursor=cursor, limit=8
            )
            ids.extend(item["id"] for item in page["items"])
            if not page["has_more"]:
                self.assertIsNone(page["next_cursor"])
                break
            cursor = page["next_cursor"]
        self.assertEqual(list(range(1, 26)), ids)

    async def test_documents_private_and_organization_routes_respect_scope(self):
        self.assertTrue(hasattr(db, "VillageDocument"), "VillageDocument must be registered")
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.VillageDocument),
                [
                    {
                        "village_document_id": 1,
                        "village_id": 1,
                        "import_key": "public",
                        "title": "Manual",
                        "kind": "document",
                        "body": "Full text",
                        "is_private": False,
                    },
                    {
                        "village_document_id": 2,
                        "village_id": 1,
                        "import_key": "private",
                        "title": "Secret",
                        "kind": "document",
                        "body": "Private",
                        "is_private": True,
                    },
                    {
                        "village_document_id": 3,
                        "village_id": 1,
                        "import_key": "organization",
                        "title": "Organization",
                        "kind": "organization",
                        "body": "Description",
                        "is_private": False,
                    },
                ],
            )
        documents = await self.service.get_section(telegram_id=101, village_id=1, section="documents")
        self.assertEqual([1], [item["id"] for item in documents["items"]])
        teams = await self.service.get_section(telegram_id=103, village_id=1, section="teams")
        self.assertEqual([], teams["items"])
        organizations = await self.service.get_section(telegram_id=103, village_id=1, section="organizations")
        self.assertEqual([("organization", 3)], [(item["kind"], item["id"]) for item in organizations["items"]])
        with self.assertRaises((AccessDeniedError, EntityNotFoundById)):
            await self.service.get_entry(telegram_id=101, village_id=1, section="documents", entry_id=2)
        entry = await self.service.get_entry(telegram_id=103, village_id=1, section="documents", entry_id=2)
        self.assertEqual("Private", entry["body"])
        with self.assertRaises(EntityNotFoundById):
            await self.service.get_entry(telegram_id=103, village_id=2, section="documents", entry_id=1)

    async def test_team_members_are_current_registered_characters_and_entry_has_no_provenance(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.Team).values(
                    team_id=1,
                    village_id=1,
                    name="Разведчики",
                    description="Правила разведки.",
                    source_url="https://example.org/provenance",
                )
            )
            connection.execute(
                sa.insert(db.TeamMember),
                [
                    {"team_id": 1, "character_id": 11, "role": "Лидер"},
                    {"team_id": 1, "character_id": 12, "role": "Разведчик"},
                    {"team_id": 1, "character_id": 13, "role": "Бывший участник"},
                ],
            )
            connection.execute(sa.update(db.Character).where(db.Character.character_id == 12).values(village_id=2))
        entry = await self.service.get_entry(telegram_id=103, village_id=1, section="teams", entry_id=1)
        self.assertEqual([{"character_id": 11, "name": "Own", "role": "Лидер"}], entry.get("members"))
        self.assertEqual("Правила разведки.", entry["body"])
        self.assertNotIn("source_url", entry)

    async def test_buildings_sort_by_type_and_filter_before_pagination(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.BuildingType),
                [
                    {"building_type_id": 1, "code": "industrial", "name": "Промышленные"},
                    {"building_type_id": 2, "code": "defensive", "name": "Оборонительные"},
                    {"building_type_id": 3, "code": "mine", "name": "Шахты"},
                ],
            )
            connection.execute(
                sa.insert(db.VillageBuilding),
                [
                    {
                        "village_building_id": index,
                        "village_id": 1,
                        "building_type_id": type_id,
                        "name": name,
                        "status": "active",
                    }
                    for index, type_id, name in (
                        (1, 1, "A factory"),
                        (2, 2, "Z wall"),
                        (3, 3, "A mine"),
                        (4, 2, "A wall"),
                        (5, 2, "B wall"),
                    )
                ],
            )
        page = await self.service.get_section(telegram_id=103, village_id=1, section="buildings")
        self.assertEqual([4, 5, 2, 1, 3], [item["id"] for item in page["items"]])
        first = await self.service.get_section(
            telegram_id=103, village_id=1, section="buildings", building_type_id=2, limit=2
        )
        self.assertEqual([4, 5], [item["id"] for item in first["items"]])
        self.assertTrue(first["has_more"])
        last = await self.service.get_section(
            telegram_id=103,
            village_id=1,
            section="buildings",
            building_type_id=2,
            cursor=first["next_cursor"],
            limit=2,
        )
        self.assertEqual([2], [item["id"] for item in last["items"]])
        self.assertFalse(last["has_more"])

    async def test_building_type_choices_are_current_village_only_and_authorized(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.BuildingType),
                [
                    {"building_type_id": 1, "code": "industrial", "name": "Промышленные"},
                    {"building_type_id": 2, "code": "defensive", "name": "Оборонительные"},
                    {"building_type_id": 3, "code": "mine", "name": "Шахты"},
                    {"building_type_id": 4, "code": "farm", "name": "Фермы"},
                ],
            )
            connection.execute(
                sa.insert(db.VillageBuilding),
                [
                    {"village_id": village_id, "building_type_id": type_id, "name": name, "status": status}
                    for village_id, type_id, name, status in (
                        (1, 1, "Factory", "active"),
                        (1, 2, "Wall", "active"),
                        (1, 3, "Planned mine", "planned"),
                        (2, 4, "Foreign farm", "active"),
                    )
                ],
            )
        first = await self.service.get_building_types(telegram_id=103, village_id=1, limit=1)
        self.assertEqual([2], [item["id"] for item in first["items"]])
        self.assertTrue(first["has_more"])
        last = await self.service.get_building_types(telegram_id=103, village_id=1, cursor=1, limit=1)
        self.assertEqual([1], [item["id"] for item in last["items"]])
        self.assertFalse(last["has_more"])
        with self.assertRaises(AccessDeniedError):
            await self.service.get_building_types(telegram_id=101, village_id=2)
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(db.Village).where(db.Village.village_id == 2).values(buildings_enabled=False))
        with self.assertRaises(AccessDeniedError):
            await self.service.get_building_types(telegram_id=103, village_id=2)

    async def test_native_staff_and_organization_rosters_follow_character_status_and_village(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.BuildingType).values(building_type_id=1, code="operational", name="Операционные")
            )
            connection.execute(
                sa.insert(db.VillageBuilding).values(
                    village_building_id=1,
                    village_id=1,
                    building_type_id=1,
                    name="Больница",
                    status="active",
                    description="Биография врача и правила лечения.",
                    source_url="https://example.org/provenance",
                )
            )
            connection.execute(
                sa.insert(db.VillageDocument).values(
                    village_document_id=1,
                    village_id=1,
                    import_key="police",
                    kind="organization",
                    title="Полиция",
                    body="Правила: https://example.org/rules",
                    source_url="https://example.org/provenance",
                )
            )
            for model, key in (
                (db.BuildingStaff, "village_building_id"),
                (db.OrganizationMember, "village_document_id"),
            ):
                connection.execute(
                    sa.insert(model),
                    [
                        {key: 1, "character_id": character_id, "role": role}
                        for character_id, role in ((11, "Рядовой"), (12, "Переведён"), (13, "Бывший участник"))
                    ],
                )
            connection.execute(sa.update(db.Character).where(db.Character.character_id == 12).values(village_id=2))
        for section, body in (
            ("buildings", "Биография врача и правила лечения."),
            ("organizations", "Правила: https://example.org/rules"),
        ):
            with self.subTest(section=section):
                entry = await self.service.get_entry(telegram_id=103, village_id=1, section=section, entry_id=1)
                self.assertEqual([{"character_id": 11, "name": "Own", "role": "Рядовой"}], entry["members"])
                self.assertEqual(body, entry["body"])
                self.assertNotIn("source_url", entry)
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(db.Character).where(db.Character.character_id == 11).values(status="archived"))
        for section in ("buildings", "organizations"):
            entry = await self.service.get_entry(telegram_id=103, village_id=1, section=section, entry_id=1)
            self.assertEqual([], entry["members"])

    async def test_private_organization_is_visible_only_to_village_administrators(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.VillageDocument).values(
                    village_document_id=1,
                    village_id=1,
                    import_key="secret-police",
                    kind="organization",
                    title="Секретная организация",
                    body="Закрытые правила.",
                    is_private=True,
                )
            )
        with self.assertRaises(AccessDeniedError):
            await self.service.get_section(telegram_id=101, village_id=1, section="organizations")
        private = await self.service.get_section(telegram_id=103, village_id=1, section="organizations")
        self.assertEqual([1], [item["id"] for item in private["items"]])
        with self.assertRaises(AccessDeniedError):
            await self.service.get_entry(telegram_id=101, village_id=1, section="organizations", entry_id=1)

    async def test_treasury_unknown_zero_disabled_and_private_source(self):
        with self.assertRaises(AccessDeniedError):
            await self.service.get_section(telegram_id=101, village_id=1, section="treasury")
        page = await self.service.get_section(telegram_id=103, village_id=1, section="treasury")
        self.assertIsNone(page["budget_ryo"])
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.Village)
                .where(db.Village.village_id == 1)
                .values(
                    budget_confirmed_at=datetime.now(timezone.utc),
                    source_storage_key="villages/konoha/source.json",
                    source_sha256="a" * 64,
                )
            )
            connection.execute(
                sa.update(db.Village)
                .where(db.Village.village_id == 2)
                .values(budget_enabled=False, buildings_enabled=False)
            )
        self.assertEqual(
            0, (await self.service.get_section(telegram_id=103, village_id=1, section="treasury"))["budget_ryo"]
        )
        with self.assertRaises(AccessDeniedError):
            await self.service.get_section(telegram_id=103, village_id=2, section="treasury")
        with self.assertRaises(AccessDeniedError):
            await self.service.get_source(telegram_id=101, village_id=1)
        source = await self.service.get_source(telegram_id=103, village_id=1)
        self.assertEqual(
            {"storage_key": "villages/konoha/source.json", "sha256": "a" * 64, "file_name": "source.json"}, source
        )
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.Village).where(db.Village.village_id == 1).values(source_storage_key="a" * 32)
            )
        source = await self.service.get_source(telegram_id=103, village_id=1)
        self.assertEqual("konoha-source.json", source["file_name"])


if __name__ == "__main__":
    unittest.main()
