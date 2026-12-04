"""Use the edited character's access for technique grants."""

import unittest
from urllib.parse import urlencode

import sqlalchemy as sa

from sw_bot.database import models as db
from tests.runtime import test_admin_village_manage as api_fixture
from tests.runtime import test_village_workspace as village_fixture


class AdminCharacterTechniqueTests(unittest.IsolatedAsyncioTestCase):
    """Run authenticated dossier and catalog requests against a shared fixture."""

    # Fields are provided by the shared runtime fixture.
    # pylint: disable=no-member

    def setUp(self):
        village_fixture.VillageWorkspaceTests.setUp(self)
        with self.manager.engine.begin() as connection:
            for model, extra in ((db.CombatTechnique, {"rank": "D"}), (db.SocialTechnique, {})):
                for owner, name, reviewed in (
                    (11, "Личная техника", True),
                    (12, "Личная техника другого героя", True),
                    (11, "Личная техника без проверки", False),
                ):
                    connection.execute(
                        sa.insert(model).values(name=name, owner_character_id=owner, access_reviewed=reviewed, **extra)
                    )

    async def call(self, suffix, *, character=11, **kwargs):
        """Send a request with the superadmin's Telegram session by default."""
        return await api_fixture.AdminVillageManageTests.call(
            self, suffix, base=f"/app/admin/characters/{character}", **{"telegram": 103, **kwargs}
        )

    async def test_superadmin_can_grant_a_private_technique_to_its_owner(self):
        """Apply a private grant only to the character named in the catalog."""
        for kind, acquisition in (("combat", db.CharacterCombatTechnique), ("social", db.CharacterSocialTechnique)):
            with self.subTest(kind=kind):
                search = f"/catalog/{kind}?" + urlencode({"q": "Личная техника"})
                matches = (await self.call(search))["matches"]
                available = [entry for entry in matches if not entry.get("access_pending")]
                self.assertEqual(["Личная техника"], [entry["name"] for entry in available])
                technique = available[0]["id"]
                other = (await self.call(search, character=12))["matches"]
                self.assertEqual(["Личная техника другого героя"], [entry["name"] for entry in other])
                path = f"/sections/{kind}"
                revision = (await self.call(path + "/edit", character=12))["revision"]
                payload = {
                    "character_id": "12",
                    "revision": revision,
                    "additions": [{"id": technique}],
                    "changes": {},
                    "reason": "Проверка доступа",
                    "submission_key": kind,
                }
                await self.call(path + "/preview", character=12, method="POST", body=payload, expected=422)
                revision = (await self.call(path + "/edit"))["revision"]
                payload.update(character_id="11", revision=revision)
                preview = await self.call(path + "/preview", method="POST", body=payload)
                result = await self.call(path + "/submit", method="POST", body={**payload, "proof": preview["proof"]})
                request_id = int(result["request"]["id"])
                workflow = self.services.workflow
                approved = await workflow.approve_request(telegram_id=103, request_id=request_id)
                with self.manager.engine.connect() as connection:
                    self.assertEqual([11], list(connection.scalars(sa.select(acquisition.character_id))))
                catalog = self.services.catalog_admin
                entry = {"telegram_id": 103, "kind": kind, "entry_id": int(technique)}
                definition = await catalog.get_entry(**entry)
                impact = await catalog.deletion_dependencies(**entry)
                self.assertEqual(1, impact["counts"]["dossier"])
                await catalog.delete_entry(
                    **entry, expected_revision=definition["revision"], impact_revision=impact["revision"]
                )
                self.assertNotIn(technique, {match["id"] for match in (await self.call(search))["matches"]})
                with self.manager.engine.connect() as connection:
                    self.assertIsNone(connection.scalar(sa.select(acquisition.character_id)))
                archived = await workflow.get_review_card(telegram_id=103, request_id=request_id)
                self.assertEqual("approved", archived.request.status)
                self.assertEqual(approved.effects, archived.request.effects)

    async def test_unreviewed_entry_is_only_suggested_to_superadmin_for_confirmation(self):
        """Keep unreviewed technique grants blocked until the superadmin confirms access."""
        for kind in ("combat", "social"):
            search = f"/catalog/{kind}?" + urlencode({"q": "Личная техника без проверки"})
            matches = (await self.call(search))["matches"]
            self.assertEqual(1, len(matches))
            self.assertTrue(matches[0]["access_pending"])
            self.assertEqual([], (await self.call(search, telegram=102))["matches"])
            self.assertEqual([], (await self.call(search, character=12))["matches"])
            rows = await self.services.catalogs.search_entries(
                telegram_id=103, kind=kind, subject_character_id=11, query="Личная техника"
            )
            self.assertEqual(["Личная техника"], [row["name"] for row in rows])
            identifier = matches[0]["id"]
            path = f"/sections/{kind}"
            revision = (await self.call(path + "/edit"))["revision"]
            proposal = {
                "character_id": "11",
                "revision": revision,
                "additions": [{"id": identifier}],
                "changes": {},
                "reason": "Проверка доступа",
                "submission_key": kind,
            }
            await self.call(path + "/preview", method="POST", body=proposal, expected=422)
            catalog = api_fixture.AdminVillageManageTests.call
            options = {"base": f"/app/admin/catalog/{kind}", "telegram": 103}
            entry = await catalog(self, f"/entries/{identifier}", **options)
            preview = await catalog(
                self,
                "/preview",
                method="POST",
                **options,
                body={
                    "entry_id": identifier,
                    "expected_revision": entry["revision"],
                    "values": {},
                    "confirm_access": True,
                },
            )
            self.assertIn("Own", {limit["value"] for limit in preview["access"]})
            saved = await catalog(self, "/save", method="POST", body=preview["reviewed"], **options)
            self.assertFalse(saved["access_pending"])
            ready = await self.call(path + "/preview", method="POST", body=proposal)
            self.assertEqual("Личная техника без проверки", ready["changes"][0]["label"])
