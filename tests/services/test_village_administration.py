"""Native village changes enforce authorization, aggregate revisions, and ledger safety."""

# SQLAlchemy exposes SQL functions dynamically.
# pylint: disable=not-callable

import unittest
from datetime import datetime, timezone

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.modules.villages.administration import VillageAdministrationService
from sw_bot.modules.villages.administration_fields import integer, validate_patch
from sw_bot.shared.errors.common import AccessDeniedError, EntityNotFoundById
from tests.business.storage import SqlManager


class VillageAdministrationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.service = VillageAdministrationService(OperationFactory(self.manager))
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.TelegramUser), [{"user_id": n, "telegram_id": 100 + n} for n in range(1, 7)]
            )
            connection.execute(
                sa.update(db.TelegramUser).where(db.TelegramUser.user_id == 3).values(is_superadmin=True)
            )
            connection.execute(
                sa.insert(db.Village),
                [
                    {"village_id": 1, "code": "kubi", "name": "Куби", "budget_ryo": 100},
                    {"village_id": 2, "code": "iwa", "name": "Ива", "budget_ryo": 50},
                    {"village_id": 3, "code": "suna", "name": "Суна", "budget_ryo": 0},
                ],
            )
            connection.execute(
                sa.update(db.Village)
                .where(db.Village.village_id == 1)
                .values(budget_confirmed_at=datetime.now(timezone.utc))
            )
            connection.execute(
                sa.update(db.Village)
                .where(db.Village.village_id == 3)
                .values(budget_enabled=False, buildings_enabled=False)
            )
            connection.execute(sa.insert(db.VillageAdmin).values(user_id=1, village_id=1))
            connection.execute(
                sa.insert(db.Character),
                [
                    {
                        "character_id": 11,
                        "user_id": 2,
                        "name": "Registered",
                        "village_id": 1,
                        "status": "active",
                        "is_active": False,
                    },
                    {
                        "character_id": 12,
                        "user_id": 4,
                        "name": "Other village",
                        "village_id": 2,
                        "status": "active",
                        "is_active": False,
                    },
                    {
                        "character_id": 13,
                        "user_id": 5,
                        "name": "Archived",
                        "village_id": 1,
                        "status": "archived",
                        "is_active": False,
                    },
                    {
                        "character_id": 14,
                        "user_id": 6,
                        "name": "Second",
                        "village_id": 1,
                        "status": "active",
                        "is_active": False,
                    },
                ],
            )
            connection.execute(
                sa.insert(db.BuildingType).values(building_type_id=1, code="operational", name="Оперативные")
            )
            connection.execute(
                sa.insert(db.VillageBuilding),
                [
                    {
                        "village_building_id": 1,
                        "village_id": 1,
                        "building_type_id": 1,
                        "name": "Root",
                        "status": "active",
                    },
                    {
                        "village_building_id": 2,
                        "village_id": 1,
                        "building_type_id": 1,
                        "name": "Child",
                        "status": "active",
                    },
                    {
                        "village_building_id": 3,
                        "village_id": 2,
                        "building_type_id": 1,
                        "name": "Foreign",
                        "status": "active",
                    },
                ],
            )
            connection.execute(
                sa.update(db.VillageBuilding)
                .where(db.VillageBuilding.village_building_id == 2)
                .values(parent_building_id=1)
            )
            connection.execute(sa.insert(db.Team).values(team_id=1, village_id=1, name="Team 1", status="active"))
            connection.execute(sa.insert(db.TeamMember).values(team_id=1, character_id=11, role="Leader"))
            connection.execute(
                sa.insert(db.VillageDocument),
                [
                    {
                        "village_document_id": 1,
                        "village_id": 1,
                        "import_key": "doc",
                        "title": "Rules",
                        "kind": "document",
                        "body": "Native https://example.org/direct",
                        "source_url": "https://source.invalid",
                    },
                    {
                        "village_document_id": 2,
                        "village_id": 1,
                        "import_key": "org",
                        "title": "Organization",
                        "kind": "organization",
                        "body": "Lore",
                        "source_url": "https://source.invalid",
                    },
                ],
            )

    async def editor(self, section, entry_id=None, telegram_id=101, village_id=1):
        return await self.service.get_editor(
            telegram_id=telegram_id, village_id=village_id, section=section, entry_id=entry_id
        )

    async def save(self, section, values, entry_id=None, key="save", **kwargs):
        editor = await self.editor(section, entry_id)
        return await self.service.save_change(
            telegram_id=101,
            village_id=1,
            section=section,
            entry_id=entry_id,
            values=values,
            expected_revision=editor["revision"],
            submission_key=key,
            reason="Reviewed correction",
            **kwargs,
        )

    def count(self, model):
        with self.manager.engine.connect() as connection:
            return connection.scalar(sa.select(sa.func.count()).select_from(model))

    async def test_team_roster_changes_notify_existing_and_affected_owners_once(self):
        roster = [{"character_id": 11, "role": "Leader"}, {"character_id": 14, "role": "Scout"}]
        editor = await self.editor("teams", 1)
        patch = {
            "telegram_id": 101,
            "village_id": 1,
            "section": "teams",
            "entry_id": 1,
            "values": {"members": roster},
            "expected_revision": editor["revision"],
        }
        await self.service.preview_change(**patch)
        self.assertEqual(0, self.count(db.NotificationOutbox))
        applied = await self.service.save_change(**patch, submission_key="assign-scout")
        self.assertEqual(applied, await self.service.save_change(**patch, submission_key="assign-scout"))
        await self.save("teams", {"description": "Training schedule"}, 1, key="description")
        await self.save("teams", {"members": roster[::-1]}, 1, key="same-roster")
        self.assertEqual(2, self.count(db.NotificationOutbox))
        await self.save("teams", {"members": roster[:1]}, 1, key="remove-scout")
        with self.manager.engine.connect() as connection:
            notices = connection.execute(
                sa.select(db.NotificationOutbox.recipient_user_id, db.NotificationOutbox.payload)
                .where(db.NotificationOutbox.event_type == "team_roster_changed")
                .order_by(db.NotificationOutbox.recipient_user_id)
            ).all()
        self.assertEqual([2, 2, 6, 6], [recipient for recipient, _ in notices])
        self.assertTrue(all("Team 1" in payload["text"] for _, payload in notices))

    async def test_scope_requires_own_village_admin_even_for_choices_and_preview(self):
        for telegram_id, village_id in ((102, 1), (101, 2)):
            with self.subTest(telegram_id=telegram_id, village_id=village_id):
                with self.assertRaises(AccessDeniedError):
                    await self.editor("profile", telegram_id=telegram_id, village_id=village_id)
                with self.assertRaises(AccessDeniedError):
                    await self.service.list_choices(telegram_id=telegram_id, village_id=village_id, kind="character")
        self.assertEqual("Ива", (await self.editor("profile", telegram_id=103, village_id=2))["values"]["name"])
        with self.assertRaises(EntityNotFoundById):
            await self.editor("buildings", 3)

    async def test_partial_profile_preview_is_read_only_and_revision_guards_lost_updates(self):
        editor = await self.editor("profile")
        preview = await self.service.preview_change(
            telegram_id=101,
            village_id=1,
            section="profile",
            values={"description": "Updated", "base_farms": 9},
            expected_revision=editor["revision"],
        )
        self.assertEqual("Updated", preview["after"]["description"])
        self.assertEqual("Куби", preview["after"]["name"])
        self.assertIsNone((await self.editor("profile"))["values"]["description"])
        result = await self.save("profile", {"description": "Updated", "base_farms": 9})
        self.assertNotEqual(editor["revision"], result["revision"])
        with self.assertRaises(ConflictError):
            await self.service.save_change(
                telegram_id=101,
                village_id=1,
                section="profile",
                values={"name": "Overwrite"},
                expected_revision=editor["revision"],
                submission_key="stale",
                reason="Correction",
            )
        self.assertEqual(1, self.count(db.VillageChange))

    async def test_allowlist_and_strict_types_reject_manual_counts_provenance_and_boolean_numbers(self):
        for values in (
            {"budget_ryo": 500},
            {"active_characters": 8},
            {"source_url": "x"},
            {"budget_enabled": True},
            {"base_farms": True},
            {"base_mines": -1},
            {"name": ""},
            {"leader_name": "x" * 257},
        ):
            with self.subTest(values=values), self.assertRaises(ApplicationValidationError):
                await self.save("profile", values)
        for values in ({"is_complex": "false"}, {"building_type_id": True}, {"status": "missing"}):
            with self.subTest(values=values), self.assertRaises(ApplicationValidationError):
                await self.save("buildings", values, 1)
        self.assertEqual(0, self.count(db.VillageChange))

    async def test_treasury_adjustment_is_atomic_nonnegative_and_idempotent(self):
        editor = await self.editor("treasury")
        kwargs = dict(
            telegram_id=101,
            village_id=1,
            section="treasury",
            values={"amount_ryo": -30, "description": "Repair"},
            expected_revision=editor["revision"],
            submission_key="money",
            reason="Approved repair",
        )
        first = await self.service.save_change(**kwargs)
        self.assertEqual(70, first["values"]["budget_ryo"])
        self.assertEqual(first, await self.service.save_change(**kwargs))
        self.assertEqual(1, self.count(db.VillageBudgetTransaction))
        with self.assertRaises(ConflictError):
            await self.service.save_change(**{**kwargs, "values": {"amount_ryo": -20, "description": "Repair"}})
        with self.assertRaises(ApplicationValidationError):
            await self.save("treasury", {"amount_ryo": -71, "description": "Too much"}, key="negative")
        with self.manager.engine.connect() as connection:
            row = connection.execute(sa.select(db.VillageBudgetTransaction)).mappings().one()
            self.assertEqual(
                (100, 70, -30, 1, "admin_adjustment"),
                (
                    row["balance_before_ryo"],
                    row["balance_after_ryo"],
                    row["amount_ryo"],
                    row["created_by"],
                    row["category"],
                ),
            )
        for values in (
            {"amount_ryo": 0, "description": "Zero"},
            {"amount_ryo": True, "description": "Bool"},
            {"amount_ryo": 1.5, "description": "Float"},
            {"amount_ryo": 1, "description": ""},
        ):
            with self.subTest(values=values), self.assertRaises(ApplicationValidationError):
                await self.save("treasury", values, key="invalid")

    async def test_disabled_sections_and_suna_awareness_cannot_be_reenabled(self):
        for section in ("treasury", "buildings", "awareness"):
            with self.subTest(section=section), self.assertRaises(AccessDeniedError):
                await self.editor(section, telegram_id=103, village_id=3)
        with self.assertRaises(ApplicationValidationError):
            await self.save("awareness", {"target_village_id": 3, "value": 2})
        with self.assertRaises(ApplicationValidationError):
            await self.save("awareness", {"target_village_id": 1, "value": 2})
        result = await self.save("awareness", {"target_village_id": 2, "value": 7})
        self.assertEqual({"target_village_id": 2, "value": 7}, result["values"])
        self.assertEqual(7, (await self.editor("awareness", 2))["values"]["value"])

    async def test_memberships_use_registered_active_same_village_characters_and_preserve_existing(self):
        result = await self.save("teams", {"name": "Renamed"}, 1)
        self.assertEqual([{"character_id": 11, "role": "Leader"}], result["values"]["members"])
        for section, entry in (("teams", 1), ("buildings", 1), ("organizations", 2)):
            for target in (12, 13, 999, True):
                with self.subTest(section=section, target=target), self.assertRaises(ApplicationValidationError):
                    await self.save(
                        section,
                        {"members": [{"character_id": target, "role": "Staff"}]},
                        entry,
                        key=f"bad-{section}-{target}",
                    )
            result = await self.save(
                section, {"members": [{"character_id": 14, "role": "Medic"}]}, entry, key=f"members-{section}"
            )
            self.assertEqual([{"character_id": 14, "role": "Medic"}], result["values"]["members"])
        self.assertEqual(1, self.count(db.BuildingStaff))
        self.assertEqual(1, self.count(db.OrganizationMember))

    async def test_legacy_parent_and_complex_fields_cannot_be_edited(self):
        for values in ({"parent_building_id": 1}, {"parent_building_id": None}, {"is_complex": True}):
            with self.subTest(values=values), self.assertRaises(ApplicationValidationError):
                await self.save("buildings", values, 1)

    async def test_create_archive_and_delete_are_audited_and_direct_urls_are_preserved(self):
        created = await self.save("buildings", {"name": "New farm", "building_type_id": 1, "status": "active"})
        archived = await self.save("buildings", {"status": "archived"}, created["entry_id"], key="archive")
        self.assertEqual("archived", archived["values"]["status"])
        editor = await self.editor("documents", 1)
        self.assertNotIn("source_url", editor["values"])
        self.assertIn("https://example.org/direct", editor["values"]["body"])
        kwargs = dict(
            telegram_id=101,
            village_id=1,
            section="documents",
            entry_id=1,
            values={"delete": True},
            expected_revision=editor["revision"],
            submission_key="delete",
            reason="Obsolete",
        )
        deleted = await self.service.save_change(**kwargs)
        self.assertTrue(deleted["values"]["delete"])
        self.assertEqual(deleted, await self.service.save_change(**kwargs))
        with self.assertRaises(EntityNotFoundById):
            await self.editor("documents", 1)
        with self.manager.engine.connect() as connection:
            audit = (
                connection.execute(sa.select(db.VillageChange).where(db.VillageChange.submission_key == "delete"))
                .mappings()
                .one()
            )
            self.assertEqual("Native https://example.org/direct", audit["before"]["body"])
            self.assertEqual(1, audit["actor_user_id"])

    async def test_entries_and_choices_are_scoped_paginated_and_minimal(self):
        page = await self.service.list_choices(telegram_id=101, village_id=1, kind="character", limit=1)
        self.assertEqual([{"id": 11, "name": "Registered"}], page["items"])
        self.assertTrue(page["has_more"])
        second = await self.service.list_choices(
            telegram_id=101, village_id=1, kind="character", cursor=page["next_cursor"], limit=1
        )
        self.assertEqual([{"id": 14, "name": "Second"}], second["items"])
        await self.save("teams", {"status": "disbanded"}, 1)
        entries = await self.service.list_entries(telegram_id=101, village_id=1, section="teams")
        self.assertEqual([{"id": 1, "name": "Team 1"}], entries["items"])
        villages = await self.service.list_choices(telegram_id=101, village_id=1, kind="village")
        self.assertEqual([{"id": 2, "name": "Ива"}], villages["items"])

    async def test_editor_resolves_references_and_member_names_without_raw_id_labels(self):
        building = await self.editor("buildings", 2)
        self.assertEqual({"building_type_id": "Оперативные"}, building.get("reference_names"))
        team = await self.editor("teams", 1)
        self.assertEqual({"11": "Registered"}, team.get("member_names"))
        awareness = await self.editor("awareness", 2)
        self.assertEqual({"target_village_id": "Ива"}, awareness.get("reference_names"))

    async def test_partial_edit_preserves_large_existing_native_body(self):
        body = "Existing native text https://example.org/document\n" * 1000
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.VillageDocument).where(db.VillageDocument.village_document_id == 1).values(body=body)
            )
        result = await self.save("documents", {"title": "Renamed rules"}, 1)
        self.assertEqual(body, result["values"]["body"])

    async def test_archived_parent_does_not_strand_existing_children(self):
        await self.save("buildings", {"status": "archived"}, 1, key="archive-parent")
        result = await self.save("buildings", {"name": "Updated child"}, 2, key="edit-child")
        self.assertEqual("Updated child", result["values"]["name"])
        self.assertNotIn("parent_building_id", result["values"])
        with self.assertRaises(ApplicationValidationError):
            await self.save(
                "buildings", {"name": "New child", "building_type_id": 1, "parent_building_id": 1}, key="new-child"
            )

    async def test_awareness_creation_cannot_overwrite_an_existing_pair_without_its_revision(self):
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(db.VillageAwareness).values(source_village_id=1, target_village_id=2, value=9))
        with self.assertRaises(ConflictError):
            await self.save("awareness", {"target_village_id": 2, "value": 3})
        self.assertEqual(9, (await self.editor("awareness", 2))["values"]["value"])
        self.assertEqual(0, self.count(db.VillageChange))

    async def test_submission_keys_are_scoped_to_actor_and_unknown_budget_is_not_invented(self):
        await self.save("profile", {"name": "First"}, key="same-key")
        editor = await self.editor("profile", telegram_id=103)
        result = await self.service.save_change(
            telegram_id=103,
            village_id=1,
            section="profile",
            values={"name": "Second"},
            expected_revision=editor["revision"],
            submission_key="same-key",
        )
        self.assertEqual("Second", result["values"]["name"])
        self.assertEqual(2, self.count(db.VillageChange))
        editor = await self.editor("treasury", telegram_id=103, village_id=2)
        self.assertIsNone(editor["values"]["budget_ryo"])
        with self.assertRaises(ApplicationValidationError):
            await self.service.save_change(
                telegram_id=103,
                village_id=2,
                section="treasury",
                values={"amount_ryo": 10, "description": "Unknown opening balance"},
                expected_revision=editor["revision"],
                submission_key="unknown-budget",
                reason="Test",
            )
        self.assertEqual(0, self.count(db.VillageBudgetTransaction))


class VillageAdministrationValidationLabelsTests(unittest.TestCase):
    def test_invalid_farm_count_and_long_name_report_human_field_names(self):
        for section, values, label in (
            ("profile", {"base_farms": -1}, "Базовое число ферм"),
            ("profile", {"name": "x" * 129}, "Название"),
            ("teams", {"members": [{"character_id": True}]}, "Персонаж"),
            ("teams", {"members": [{"character_id": 1, "role": "x" * 129}]}, "Роль"),
        ):
            with self.subTest(section=section, values=values):
                with self.assertRaises(ApplicationValidationError) as raised:
                    validate_patch(section, values)
                self.assertTrue(raised.exception.public_message.startswith(label + ":"))

    def test_unknown_internal_field_uses_generic_russian_label(self):
        with self.assertRaises(ApplicationValidationError) as raised:
            integer(0, "internal_field", minimum=1)
        self.assertTrue(raised.exception.public_message.startswith("Поле:"))
        self.assertNotIn("internal_field", raised.exception.public_message)


if __name__ == "__main__":
    unittest.main()
