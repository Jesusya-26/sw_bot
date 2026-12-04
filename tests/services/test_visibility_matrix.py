"""Exercise role boundaries through application entry points, not just hidden buttons."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.application.operations import OperationFactory
from sw_bot.bootstrap.services import create_services
from sw_bot.database import models as db
from sw_bot.interfaces.telegram.handlers.village_views import handle_village_callback
from sw_bot.modules.catalogs.service import resolve
from sw_bot.modules.workflow.access import load_character_context, load_request_context
from sw_bot.modules.workflow.apply import preview_effects
from sw_bot.modules.workflow.queries import project_effect_payload
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business.documents import MemoryDocumentStore
from tests.business.storage import SqlManager


class VisibilityMatrixTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.services = create_services(self.manager, documents=MemoryDocumentStore())
        self.operations = OperationFactory(self.manager)
        with self.manager.engine.begin() as conn:
            for user_id in range(1, 7):
                conn.execute(
                    sa.insert(db.TelegramUser).values(
                        user_id=user_id,
                        telegram_id=100 + user_id,
                        is_superadmin=user_id == 3,
                        username=f"player_{user_id}",
                    )
                )
            for village_id in (1, 2):
                conn.execute(
                    sa.insert(db.Village).values(
                        village_id=village_id, code=f"v{village_id}", name=f"Village {village_id}"
                    )
                )
            conn.execute(sa.insert(db.VillageAdmin), [dict(user_id=2, village_id=1), dict(user_id=5, village_id=2)])
            conn.execute(sa.insert(db.Rank).values(rank_id=1, name="Генин", code="genin", sort_order=1))
            for clan_id, village_id in ((1, 1), (2, 2), (3, None)):
                conn.execute(sa.insert(db.Clan).values(clan_id=clan_id, village_id=village_id, name=f"Clan {clan_id}"))
            for user_id in (1, 3, 4, 6):
                conn.execute(
                    sa.insert(db.Character).values(
                        character_id=user_id * 10,
                        user_id=user_id,
                        name=f"Hero {user_id}",
                        village_id=2 if user_id == 6 else 1,
                        rank_id=1,
                        clan_id=1 if user_id == 1 else None,
                        status="active",
                        is_active=True,
                    )
                )
            conn.execute(sa.insert(db.Element).values(element_id=1, code="fire", name="Катон", kind="basic_element"))
            conn.execute(
                sa.insert(db.StatType).values(
                    stat_type_id=1, code="fire_control", name="Катон", kind="chakra_control", sort_order=1, element_id=1
                )
            )
            for technique_id, fields in (
                (1, {}),
                (2, {"clan_id": 1}),
                (3, {"clan_id": 2}),
                (4, {"clan_id": 3}),
                (5, {"owner_character_id": 10}),
                (6, {"owner_character_id": 40}),
                (7, {"chakra_control_stat_id": 1}),
            ):
                conn.execute(
                    sa.insert(db.CombatTechnique).values(
                        combat_technique_id=technique_id,
                        name=f"Technique {technique_id}",
                        access_reviewed=True,
                        **fields,
                    )
                )
            for request_id, user_id in ((1, 1), (3, 3), (6, 6)):
                conn.execute(
                    sa.insert(db.Request).values(
                        request_id=request_id,
                        submitter_user_id=user_id,
                        subject_character_id=user_id * 10,
                        subject_village_id=1 if user_id != 6 else 2,
                        request_type="manual_adjustment",
                        status="pending",
                        submitter_comment="Correction",
                    )
                )
                conn.execute(sa.insert(db.RequestPayload).values(request_id=request_id, snapshot={"effects": []}))

    async def test_overview_matches_the_full_dossier_without_hydrating_other_sections(self):
        service = self.services.character_queries
        queries = []

        def record_query(_connection, _cursor, sql, _parameters, _context, _executemany):
            queries.append(sql)

        sa.event.listen(self.manager.engine, "before_cursor_execute", record_query)
        try:
            full = await service.get_dossier(telegram_id=101, character_id=10)
            full_query_count = len(queries)
            queries.clear()
            selection = await service.get_dossier(telegram_id=101, character_id=10, sections=("profile", "development"))
        finally:
            sa.event.remove(self.manager.engine, "before_cursor_execute", record_query)
        self.assertEqual(selection.sections, {key: full.sections[key] for key in selection.sections})
        self.assertEqual(set(selection.sections), {"profile", "development"})
        self.assertFalse(any("inventory_items" in sql or "combat_techniques" in sql for sql in queries))
        self.assertLess(len(queries), full_query_count)

    async def test_selective_and_metadata_only_reads_protect_private_dossiers(self):
        service = self.services.character_queries
        for sections in ((), ("wallet",)):
            with self.subTest(sections=sections), self.assertRaises(AccessDeniedError):
                await service.get_dossier(telegram_id=102, character_id=30, sections=sections)
        selected = await service.get_dossier(telegram_id=101, character_id=10, sections=())
        self.assertEqual(selected.name, "Hero 1")
        self.assertEqual(selected.sections, {})

    async def test_superadmin_character_is_listed_but_all_private_read_paths_are_denied(self):
        rows = await self.services.character_queries.list_visible(telegram_id=102)
        self.assertIn(30, [row.character_id for row in rows])
        for method, args in (
            (self.services.character_queries.get_dossier, dict(character_id=30)),
            (self.services.character_queries.get_source, dict(character_id=30)),
            (self.services.character_queries.list_wallet_transactions, dict(character_id=30)),
            (self.services.attachments.list_for_target, dict(target_kind="character", target_id=30)),
        ):
            with self.subTest(method=method.__name__), self.assertRaises(AccessDeniedError):
                await method(telegram_id=102, **args)

    async def test_context_and_effects_protect_superadmin_and_foreign_characters(self):
        async with self.operations.by_telegram_id(102) as op:
            for target in (30, 60):
                with self.subTest(target=target), self.assertRaises(AccessDeniedError):
                    await load_character_context(op.connection, op.actor, target, admin=True)
            with self.assertRaises(AccessDeniedError):
                await preview_effects(
                    op.connection, op.actor, [{"kind": "wallet", "character_id": 30, "amount_ryo": 10}]
                )

    async def test_protected_requests_are_absent_from_queue_and_direct_access(self):
        rows = await self.services.workflow.list_review_queue(telegram_id=102)
        self.assertEqual([1], [row.request_id for row in rows])
        for review in (False, True):
            async with self.operations.by_telegram_id(102) as op:
                for request_id in (3, 6):
                    with self.subTest(review=review, request_id=request_id), self.assertRaises(AccessDeniedError):
                        await load_request_context(op.connection, op.actor, request_id, review=review)

    async def test_technique_scope_is_identical_for_search_lookup_and_direct_ids(self):
        for telegram_id, allowed in (
            (101, {1, 2, 5}),
            (102, {1, 2, 4, 5, 6, 7}),
            (105, {1, 3, 4, 7}),
            (103, set(range(1, 8))),
        ):
            rows = await self.services.catalogs.search_entries(telegram_id=telegram_id, kind="combat")
            self.assertEqual(allowed, {row["combat_technique_id"] for row in rows}, telegram_id)
            for technique_id in range(1, 8):
                matches = await self.services.catalogs.resolve_reference(
                    telegram_id=telegram_id, kind="combat", reference=f"Technique {technique_id}"
                )
                self.assertEqual(bool(matches), technique_id in allowed)
                if technique_id not in allowed:
                    with self.assertRaises(ApplicationValidationError):
                        await self.services.catalogs.get_entry(
                            telegram_id=telegram_id, kind="combat", entry_id=technique_id
                        )

    async def test_catalog_enrichment_cannot_bypass_technique_scope(self):
        rows = await self.services.catalogs.resolve_technique_views(
            telegram_id=101, techniques=[{"name": "Technique 3"}, {"name": "Technique 7"}]
        )
        self.assertTrue(all("catalog_entry" not in row for row in rows))

    async def test_multiline_technique_input_obeys_catalog_visibility(self):
        with self.manager.engine.begin() as conn:
            conn.execute(sa.insert(db.CombatTechnique).values(combat_technique_id=90, name="Hidden technique"))
        preview = await self.services.batch_changes.compile(
            telegram_id=101, character_id=10, category="combat", text="Добавить Hidden technique"
        )
        self.assertFalse(preview.is_valid)
        self.assertFalse(preview.effects)

    async def test_catalog_village_lookup_does_not_expose_treasury_or_internal_metadata(self):
        for user in (101, 102, 105):
            for method, kwargs in (
                (self.services.catalogs.search_entries, {}),
                (self.services.catalogs.get_entry, {"entry_id": 1}),
                (self.services.catalogs.resolve_reference, {"reference": "Village 1"}),
            ):
                result = await method(telegram_id=user, kind="village", **kwargs)
                for row in result if isinstance(result, list) else [result]:
                    self.assertEqual(set(row), {"village_id", "name"})

    async def test_author_lookup_hides_superadmin_and_foreign_characters(self):
        rows = await self.services.catalogs.search_entries(telegram_id=102, kind="author")
        self.assertEqual({10, 40}, {row["character_id"] for row in rows})

    async def test_role_changes_and_transfer_revoke_access_without_new_buttons(self):
        await self.services.character_queries.get_dossier(telegram_id=102, character_id=40)
        with self.manager.engine.begin() as conn:
            conn.execute(sa.update(db.TelegramUser).where(db.TelegramUser.user_id == 4).values(is_superadmin=True))
        with self.assertRaises(AccessDeniedError):
            await self.services.character_queries.get_dossier(telegram_id=102, character_id=40)
        with self.manager.engine.begin() as conn:
            conn.execute(sa.update(db.TelegramUser).where(db.TelegramUser.user_id == 4).values(is_superadmin=False))
            conn.execute(sa.update(db.Character).where(db.Character.character_id == 40).values(village_id=2))
        with self.assertRaises(AccessDeniedError):
            await self.services.character_queries.get_source(telegram_id=102, character_id=40)
        await self.services.character_queries.get_dossier(telegram_id=105, character_id=40)

    async def test_attachment_ids_do_not_bypass_current_owner_privacy(self):
        uploaded = await self.services.attachments.upload(
            telegram_id=103,
            target_kind="character",
            target_id=30,
            content=b"Private file",
            filename="notes.txt",
            submission_key="private-notes",
        )
        for user in (101, 102, 105):
            for method in (
                self.services.attachments.get,
                self.services.attachments.download,
                self.services.attachments.delete,
            ):
                with self.subTest(user=user, method=method.__name__), self.assertRaises(AccessDeniedError):
                    await method(telegram_id=user, attachment_id=uploaded.attachment_id)
        self.assertEqual(
            (await self.services.attachments.download(telegram_id=103, attachment_id=uploaded.attachment_id)).content,
            b"Private file",
        )

    async def test_superadmin_subject_notifies_only_superadmins(self):
        recipients = await self.services.workflow.list_notification_recipients(telegram_id=103, character_id=30)
        self.assertEqual([3], [row["user_id"] for row in recipients])

    async def test_adding_element_immediately_grants_its_techniques(self):
        with self.manager.engine.begin() as conn:
            conn.execute(sa.insert(db.CharacterElement).values(character_id=10, element_id=1))
        self.assertIn(
            7,
            {
                row["combat_technique_id"]
                for row in await self.services.catalogs.search_entries(telegram_id=101, kind="combat")
            },
        )

    async def test_unreviewed_technique_is_hidden_until_superadmin_confirms_access(self):
        with self.manager.engine.begin() as conn:
            conn.execute(sa.insert(db.CombatTechnique).values(combat_technique_id=9, name="Unreviewed"))
        for user in (101, 102, 105):
            self.assertFalse(
                await self.services.catalogs.resolve_reference(telegram_id=user, kind="combat", reference="Unreviewed")
            )
        entry = await self.services.catalog_admin.get_entry(telegram_id=103, kind="combat", entry_id=9)
        values = entry["values"]
        values["fields"]["access_reviewed"] = True
        await self.services.catalog_admin.save_entry(
            telegram_id=103, kind="combat", entry_id=9, values=values, expected_revision=entry["revision"]
        )
        self.assertTrue(
            await self.services.catalogs.resolve_reference(telegram_id=101, kind="combat", reference="Unreviewed")
        )

    async def test_generic_import_cannot_self_confirm_technique_access(self):
        resolution = {"techniques.0.name": {"create_new": True, "metadata": {"access_reviewed": True}}}
        async with self.operations.by_telegram_id(102) as op:
            with self.assertRaises(ApplicationValidationError):
                await resolve(
                    op.connection,
                    "combat",
                    "Forged public technique",
                    "techniques.0.name",
                    resolution,
                    create=True,
                    actor=op.actor,
                )
        with self.manager.engine.connect() as conn:
            self.assertIsNone(
                conn.execute(
                    sa.select(db.CombatTechnique.combat_technique_id).where(
                        db.CombatTechnique.name == "Forged public technique"
                    )
                ).scalar_one_or_none()
            )
        async with self.operations.by_telegram_id(103) as op:
            identifier = await resolve(
                op.connection, "combat", "Reviewed import", "techniques.0.name", resolution, create=True, actor=op.actor
            )
        self.assertEqual(
            (await self.services.catalogs.get_entry(telegram_id=101, kind="combat", entry_id=identifier))["name"],
            "Reviewed import",
        )

    async def test_genome_without_control_is_a_separate_visibility_requirement(self):
        with self.manager.engine.begin() as conn:
            conn.execute(
                sa.insert(db.Element).values(
                    element_id=2,
                    code="eye",
                    name="Додзюцу",
                    kind="kekkei_genkai",
                    is_dojutsu=True,
                    has_chakra_control=False,
                )
            )
            conn.execute(
                sa.insert(db.CombatTechnique).values(
                    combat_technique_id=8, name="Eye technique", required_element_id=2, access_reviewed=True
                )
            )
        self.assertFalse(
            await self.services.catalogs.resolve_reference(telegram_id=101, kind="combat", reference="Eye technique")
        )
        with self.manager.engine.begin() as conn:
            conn.execute(sa.insert(db.CharacterElement).values(character_id=10, element_id=2))
        self.assertTrue(
            await self.services.catalogs.resolve_reference(telegram_id=101, kind="combat", reference="Eye technique")
        )

    async def test_map_filters_private_buildings_before_pagination(self):
        with self.manager.engine.begin() as conn:
            for index, code in ((1, "entertainment"), (2, "operational")):
                conn.execute(sa.insert(db.BuildingType).values(building_type_id=index, code=code, name=code))
                conn.execute(
                    sa.insert(db.VillageBuilding).values(
                        village_building_id=index,
                        village_id=1,
                        building_type_id=index,
                        name=f"Building {index}",
                        status="active",
                        map_x=index,
                        map_y=1,
                    )
                )
        for user, expected in ((101, [1]), (102, [1, 2]), (103, [1, 2])):
            page = await self.services.villages.get_section(telegram_id=user, village_id=1, section="map")
            self.assertEqual([item["id"] for item in page["items"]], expected)
        with self.assertRaises(AccessDeniedError):
            await self.services.villages.get_section(telegram_id=105, village_id=1, section="map")

    async def test_map_is_available_even_before_a_village_has_buildings(self):
        with self.manager.engine.begin() as conn:
            conn.execute(sa.update(db.Village).where(db.Village.village_id == 1).values(buildings_enabled=False))
        page = await self.services.villages.get_section(telegram_id=101, village_id=1, section="map")
        self.assertEqual(page["items"], [])
        message = SimpleNamespace(answer=AsyncMock())
        await handle_village_callback(message, self.services, 101, "vcard", ["1", "0"])
        buttons = [button for row in message.answer.call_args.kwargs["reply_markup"].inline_keyboard for button in row]
        self.assertTrue(any(button.text == "Карта" for button in buttons))

    async def test_roster_buttons_open_real_players_and_never_foreign_dossiers(self):
        message = SimpleNamespace(answer=AsyncMock())
        await handle_village_callback(message, self.services, 101, "vsection", ["1", "shinobi", "0"])
        buttons = [button for row in message.answer.call_args.kwargs["reply_markup"].inline_keyboard for button in row]
        peer = next(button for button in buttons if "Hero 4" in button.text)
        self.assertEqual(peer.url, "https://t.me/player_4")
        self.assertIsNone(peer.callback_data)

    async def test_shared_mission_does_not_disclose_other_participants_private_fields(self):
        mission = await self.services.missions.create_mission(
            telegram_id=103,
            village_id=None,
            title="Общая",
            description="Проверка",
            mission_rank="D",
            max_participants=3,
        )
        for character_id in (10, 30):
            await self.services.missions.assign_participant(
                telegram_id=103, mission_id=mission.mission_id, character_id=character_id
            )
        view = await self.services.missions.get_mission(telegram_id=101, mission_id=mission.mission_id)
        peer = next(row for row in view.participants if row["character_id"] == 30)
        self.assertEqual(set(peer), {"character_id", "name"})

    async def test_request_projection_hides_other_mission_rewards_including_final_snapshots(self):
        value = {
            "snapshot": {
                "participants": [
                    {"character_id": target, "reward_ryo": 100, "notes": "Private"} for target in (10, 30, 60)
                ]
            }
        }
        for user in (101, 102):
            async with self.operations.by_telegram_id(user) as op:
                result = await project_effect_payload(op.connection, op.actor, value)
            self.assertEqual([row["character_id"] for row in result["snapshot"]["participants"]], [10])
        self.assertEqual(len(value["snapshot"]["participants"]), 3)

    async def test_archiving_by_superadmin_preserves_requests_and_wallet_ledger(self):
        with self.manager.engine.begin() as conn:
            conn.execute(sa.insert(db.CharacterWallet).values(character_id=30, balance_ryo=10))
            conn.execute(
                sa.insert(db.WalletTransaction).values(
                    wallet_transaction_id=1,
                    character_id=30,
                    amount_ryo=10,
                    balance_before_ryo=0,
                    balance_after_ryo=10,
                    source_request_id=3,
                    operation_key="historical-award",
                    description="Награда",
                    created_by=3,
                )
            )
        request = await self.services.workflow.submit_status_change(
            telegram_id=103, character_id=30, status="archived", submission_key="archive"
        )
        await self.services.workflow.approve_request(telegram_id=103, request_id=request.request_id)
        with self.manager.engine.connect() as conn:
            self.assertEqual(
                conn.execute(sa.select(db.Character.status).where(db.Character.character_id == 30)).scalar_one(),
                "archived",
            )
            self.assertIsNotNone(
                conn.execute(sa.select(db.Request.request_id).where(db.Request.request_id == 3)).scalar_one()
            )
            self.assertEqual(conn.execute(sa.select(db.WalletTransaction.description)).scalar_one(), "Награда")
        self.assertTrue((await self.services.workflow.get_request(telegram_id=103, request_id=3)).payload is not None)


if __name__ == "__main__":
    unittest.main()
