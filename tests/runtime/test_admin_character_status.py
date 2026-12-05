"""Verify that the native status form creates the same scoped, revision-bound requests."""

import unittest
from uuid import uuid4

import sqlalchemy as sa

from sw_bot.database import models as db
from tests.runtime import test_dossier_workspace as dossier_fixture

BASE = "/app/admin/characters/41/status/edit"


class AdminCharacterStatusTests(unittest.IsolatedAsyncioTestCase):
    setUp = dossier_fixture.DossierWorkspaceTests.setUp
    request = dossier_fixture.DossierWorkspaceTests.request

    async def test_only_superadmin_sees_and_can_submit_village(self):
        state = await self.request(BASE, telegram_id=803)
        self.assertEqual("Хаяси Мидори", state["name"])
        self.assertEqual({"id": "1", "name": "Чунин"}, state["current"]["rank"])
        self.assertEqual({"rank", "clan", "village"}, set(state["catalogs"]))
        scoped = await self.request(BASE, telegram_id=804)
        self.assertEqual({"rank", "clan"}, set(scoped["catalogs"]))
        await self.request(BASE, telegram_id=801, expected=403)
        await self.request(BASE.replace("41", "42"), telegram_id=804, expected=403)
        change = {
            "character_id": "41",
            "profile_version": state["profile_version"],
            "changes": {"village_id": "2"},
            "submission_key": str(uuid4()),
        }
        await self.request(BASE, change, telegram_id=804, expected=403)
        await self.request(BASE, change, telegram_id=803, expected=201)

    async def test_combined_fields_retry_and_stale_version(self):
        state = await self.request(BASE, telegram_id=804)
        change = {
            "character_id": "41",
            "profile_version": state["profile_version"],
            "changes": {"status": "archived", "clan_id": None},
            "submission_key": str(uuid4()),
        }
        sent = await self.request(BASE, change, telegram_id=804, expected=201)
        self.assertEqual("pending", sent["status"])
        self.assertEqual(sent, await self.request(BASE, change, telegram_id=804, expected=201))
        with self.manager.engine.begin() as conn:
            proposal = (
                conn.execute(
                    sa.select(db.CharacterProfileRequestDetail).where(
                        db.CharacterProfileRequestDetail.request_id == int(sent["id"])
                    )
                )
                .mappings()
                .one()
            )
            self.assertEqual("status_change", proposal["operation"])
            self.assertEqual("archived", proposal["status"])
            self.assertIsNone(proposal["clan_id"])
            conn.execute(
                sa.update(db.Character)
                .where(db.Character.character_id == 41)
                .values(profile_version=db.Character.profile_version + 1)
            )
        await self.request(
            BASE,
            {**change, "submission_key": str(uuid4())},
            telegram_id=804,
            expected=409,
        )

    async def test_scoped_admin_can_assign_an_existing_character_to_a_clan(self):
        with self.manager.engine.begin() as conn:
            village = conn.scalar(sa.select(db.Character.village_id).where(db.Character.character_id == 41))
            other_village = conn.scalar(
                sa.select(db.Village.village_id).where(db.Village.village_id != village).limit(1)
            )
            conn.execute(
                sa.insert(db.Clan),
                [
                    {"clan_id": 88, "village_id": village, "name": "Ушинатта"},
                    {"clan_id": 89, "village_id": other_village, "name": "Другой клан"},
                ],
            )
        state = await self.request(BASE, telegram_id=804)
        change = {
            "character_id": "41",
            "profile_version": state["profile_version"],
            "changes": {"clan_id": "88"},
            "submission_key": str(uuid4()),
        }
        await self.request(BASE, {**change, "changes": {"clan_id": "89"}}, telegram_id=804, expected=400)
        request = await self.request(BASE, change, telegram_id=804, expected=201)
        await self.services.workflow.approve_request(telegram_id=803, request_id=int(request["id"]))
        state = await self.request(BASE, telegram_id=804)
        self.assertEqual({"id": "88", "name": "Ушинатта"}, state["current"]["clan"])
