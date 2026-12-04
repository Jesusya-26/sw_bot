import unittest

import sqlalchemy as sa
from sqlalchemy.sql.functions import count

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.application.operations import OperationFactory
from sw_bot.database.models import (
    Character,
    CombatTechnique,
    DossierImport,
    Rank,
    Request,
    TelegramUser,
    Village,
    VillageAdmin,
    WorkflowDraft,
)
from sw_bot.modules.dossiers.service import DossierImportService
from sw_bot.modules.identity.service import IdentityService
from sw_bot.modules.workflow.service import WorkflowService
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business.documents import MemoryDocumentStore
from tests.business.registration import seed_approved_registration
from tests.business.storage import SqlManager


class ImportTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.operations = OperationFactory(self.manager)
        self.store = MemoryDocumentStore()
        self.service = DossierImportService(self.operations, self.store)
        self.workflow = WorkflowService(self.operations)
        with self.manager.engine.begin() as conn:
            conn.execute(sa.insert(TelegramUser), [dict(user_id=1, telegram_id=101), dict(user_id=2, telegram_id=102)])
            conn.execute(sa.insert(Village).values(village_id=7, code="konoha", name="Коноха"))
            conn.execute(sa.insert(Rank).values(rank_id=1, code="genin", name="Генин", sort_order=1))
            conn.execute(sa.insert(VillageAdmin).values(user_id=2, village_id=7))
            seed_approved_registration(conn, owner_user_id=1, village_id=7, reviewer_user_id=2)

    async def test_draft_survives_service_restart_and_detects_stale_update(self):
        draft = await self.service.start_import(telegram_id=101)
        changed = await self.service.update_draft(
            telegram_id=101,
            draft_id=draft.draft_id,
            snapshot={"profile": {"name": "Куби", "village": "konoha", "rank": "genin"}},
            expected_revision=draft.revision,
        )
        restarted = DossierImportService(self.operations, self.store)
        restored = await restarted.get_draft(telegram_id=101)
        self.assertEqual("Куби", restored.payload["snapshot"]["profile"]["name"])
        with self.assertRaises(ConflictError):
            await self.service.update_draft(
                telegram_id=101,
                draft_id=draft.draft_id,
                snapshot={"profile": {"name": "Старый"}},
                expected_revision=draft.revision,
            )
        self.assertGreater(changed.revision, draft.revision)

    async def test_discard_current_draft_closes_its_resolved_id(self):
        draft = await self.service.start_import(telegram_id=101)
        await self.service.discard_draft(telegram_id=101, draft_id=None, expected_revision=draft.revision)
        self.assertIsNone(await self.service.get_draft(telegram_id=101))
        replacement = await self.service.start_import(telegram_id=101)
        self.assertNotEqual(draft.draft_id, replacement.draft_id)

    async def test_submit_current_draft_closes_it_and_uses_resolved_id_for_retry(self):
        draft = await self.service.start_import(telegram_id=101)
        await self.service.add_source(telegram_id=101, draft_id=None, text="Имя: Куби")
        await self.service.update_draft(telegram_id=101, draft_id=None, snapshot={"profile": {"name": "Куби"}})
        request = await self.service.submit_import(telegram_id=101, draft_id=None)
        self.assertIsNone(await self.service.get_draft(telegram_id=101))
        retry = await self.service.submit_import(telegram_id=101, draft_id=draft.draft_id)
        self.assertEqual(request.request_id, retry.request_id)
        with self.manager.engine.connect() as connection:
            key = connection.execute(
                sa.select(Request.submission_key).where(Request.request_id == request.request_id)
            ).scalar_one()
        self.assertEqual(f"dossier:{draft.draft_id}", key)

    async def test_submission_key_retries_current_draft_after_it_has_closed(self):
        await self.service.start_import(telegram_id=101)
        await self.service.add_source(telegram_id=101, draft_id=None, text="Имя: Куби")
        await self.service.update_draft(telegram_id=101, draft_id=None, snapshot={"profile": {"name": "Куби"}})
        first = await self.service.submit_import(telegram_id=101, draft_id=None, submission_key="stable-import")
        retry = await self.service.submit_import(telegram_id=101, draft_id=None, submission_key="stable-import")
        self.assertEqual(first.request_id, retry.request_id)

    async def test_commands_without_a_current_draft_raise_domain_errors(self):
        for command in (self.service.submit_import, self.service.discard_draft):
            with self.subTest(command=command.__name__), self.assertRaises(ApplicationValidationError):
                await command(telegram_id=101, draft_id=None)

    async def test_source_is_preserved_and_import_is_atomic_and_retry_safe(self):
        draft = await self.service.start_import(telegram_id=101)
        draft = await self.service.add_source(
            telegram_id=101, draft_id=draft.draft_id, text="Имя: Куби\nДеревня: Коноха\nРанг: Генин"
        )
        draft = await self.service.update_draft(
            telegram_id=101,
            draft_id=draft.draft_id,
            snapshot={
                "profile": {"name": "Куби", "village": "konoha", "rank": "genin"},
                "battle_statistics": {"wins": 2, "losses": 1},
                "wallet_ryo": None,
            },
            expected_revision=draft.revision,
        )
        request = await self.service.submit_import(telegram_id=101, draft_id=draft.draft_id)
        retry = await self.service.submit_import(telegram_id=101, draft_id=draft.draft_id)
        self.assertEqual(request.request_id, retry.request_id)
        approved = await self.workflow.approve_request(telegram_id=102, request_id=request.request_id)
        self.assertIsNotNone(approved.result_character_id)
        with self.manager.engine.connect() as conn:
            self.assertEqual(1, conn.execute(sa.select(count()).select_from(Character)).scalar_one())
            self.assertEqual(0, conn.execute(sa.text("SELECT count(*) FROM character_wallets")).scalar_one())
            self.assertIsNone(conn.execute(sa.text("SELECT draws FROM character_battle_statistics")).scalar_one())
            original = conn.execute(sa.select(DossierImport.snapshot)).scalar_one()
            self.assertEqual("Куби", original["profile"]["name"])
            key = conn.execute(sa.text("SELECT storage_key FROM dossier_sources")).scalar_one()
            self.assertIn("Куби", (await self.store.read(key)).decode())
        with self.assertRaises(ConflictError):
            await self.service.start_import(telegram_id=101)
        with self.manager.engine.begin() as conn:
            conn.execute(
                sa.update(Character).where(Character.character_id == approved.result_character_id).values(village_id=8)
            )
        with self.assertRaises(AccessDeniedError):
            await self.workflow.get_request(telegram_id=102, request_id=request.request_id)
        with self.assertRaises(AccessDeniedError):
            await self.workflow.list_sources(telegram_id=102, request_id=request.request_id)
        self.assertEqual([], await self.workflow.list_review_queue(telegram_id=102, status="approved"))

    async def test_pending_import_blocks_duplicate_submission(self):
        draft = await self.service.start_import(telegram_id=101)
        draft = await self.service.add_source(telegram_id=101, draft_id=draft.draft_id, text="Имя: Куби")
        draft = await self.service.update_draft(
            telegram_id=101,
            draft_id=draft.draft_id,
            snapshot={"profile": {"name": "Куби", "village": "konoha", "rank": "genin"}},
            expected_revision=draft.revision,
        )
        await self.service.submit_import(telegram_id=101, draft_id=draft.draft_id)
        state = await IdentityService(self.operations).get_onboarding_state(telegram_id=101)
        self.assertEqual("pending", state.state)
        with self.assertRaises(ConflictError):
            await self.service.start_import(telegram_id=101)

    async def test_review_reports_invalid_modified_stack_before_writing_game_data(self):
        draft = await self.service.start_import(telegram_id=101)
        draft = await self.service.add_source(telegram_id=101, draft_id=draft.draft_id, text="Имя: Куби")
        draft = await self.service.update_draft(
            telegram_id=101,
            draft_id=draft.draft_id,
            snapshot={
                "profile": {"name": "Куби", "village": "konoha", "rank": "genin"},
                "inventory": [
                    {
                        "key": "kunai",
                        "name": "Кунай",
                        "quantity": "2",
                        "condition": "good",
                        "location": "carried",
                        "is_container": False,
                        "modifications": [{"name": "Печать", "modification_type": "seal", "description": "Текст"}],
                    }
                ],
            },
            expected_revision=draft.revision,
        )
        request = await self.service.submit_import(telegram_id=101, draft_id=draft.draft_id)
        await self.workflow.save_review_draft(
            telegram_id=102, request_id=request.request_id, resolutions={"inventory.0.name": {"create_new": True}}
        )
        preview = await self.workflow.preview_decision(telegram_id=102, request_id=request.request_id)
        self.assertFalse(preview.can_approve)
        self.assertTrue(any("количеств" in issue for issue in preview.issues))

    async def test_stale_parse_submit_and_discard_cannot_change_newer_draft(self):
        draft = await self.service.start_import(telegram_id=101)
        draft = await self.service.add_source(telegram_id=101, draft_id=draft.draft_id, text="Имя: Куби")
        changed = await self.service.update_draft(
            telegram_id=101,
            draft_id=draft.draft_id,
            snapshot={"profile": {"name": "Новое имя", "village": "konoha", "rank": "genin"}},
            expected_revision=draft.revision,
        )
        for method in (self.service.parse_source, self.service.submit_import, self.service.discard_draft):
            with self.subTest(method=method.__name__), self.assertRaises(ConflictError):
                await method(telegram_id=101, draft_id=draft.draft_id, expected_revision=draft.revision)
        current = await self.service.get_draft(telegram_id=101, draft_id=draft.draft_id)
        self.assertEqual(changed.revision, current.revision)
        self.assertEqual("Новое имя", current.payload["snapshot"]["profile"]["name"])

    async def test_review_snapshot_change_invalidates_old_catalog_resolutions(self):
        draft = await self.service.start_import(telegram_id=101)
        draft = await self.service.add_source(telegram_id=101, draft_id=draft.draft_id, text="Имя: Куби")
        draft = await self.service.update_draft(
            telegram_id=101,
            draft_id=draft.draft_id,
            snapshot={"profile": {"name": "Куби", "village": "konoha", "rank": "genin"}, "classes": ["Старый класс"]},
            expected_revision=draft.revision,
        )
        request = await self.service.submit_import(telegram_id=101, draft_id=draft.draft_id)
        reviewed = await self.workflow.save_review_draft(
            telegram_id=102, request_id=request.request_id, resolutions={"classes.0": {"create_new": True}}
        )
        snapshot = dict(reviewed.payload["snapshot"])
        snapshot["classes"] = ["Совсем другой класс"]
        changed = await self.workflow.save_review_draft(
            telegram_id=102, request_id=request.request_id, snapshot=snapshot, expected_version=reviewed.revision
        )
        self.assertEqual({}, changed.payload["resolutions"])

    async def test_only_superadmin_can_publish_a_technique_during_dossier_import(self):
        draft = await self.service.start_import(telegram_id=101)
        await self.service.add_source(telegram_id=101, draft_id=draft.draft_id, text="Имя: Куби")
        await self.service.update_draft(
            telegram_id=101,
            draft_id=draft.draft_id,
            snapshot={
                "profile": {"name": "Куби", "village": "konoha", "rank": "genin"},
                "techniques": [
                    {"kind": "combat", "name": "Новая техника", "rank": "E", "status": "known", "training_posts": 0}
                ],
            },
        )
        request = await self.service.submit_import(telegram_id=101, draft_id=draft.draft_id)
        resolutions = {"techniques.0.name": {"create_new": True, "metadata": {"access_reviewed": True}}}
        await self.workflow.save_review_draft(telegram_id=102, request_id=request.request_id, resolutions=resolutions)
        preview = await self.workflow.preview_decision(telegram_id=102, request_id=request.request_id)
        self.assertFalse(preview.can_approve)
        self.assertTrue(any("только суперадминистратор" in issue for issue in preview.issues))
        with self.assertRaises(ConflictError):
            await self.workflow.approve_request(telegram_id=102, request_id=request.request_id)
        with self.manager.engine.begin() as conn:
            self.assertFalse(conn.execute(sa.select(CombatTechnique.combat_technique_id)).all())
            conn.execute(sa.insert(TelegramUser).values(user_id=3, telegram_id=103, is_superadmin=True))
        await self.workflow.save_review_draft(telegram_id=103, request_id=request.request_id, resolutions=resolutions)
        result = await self.workflow.approve_request(telegram_id=103, request_id=request.request_id)
        self.assertIsNotNone(result.result_character_id)
        with self.manager.engine.connect() as conn:
            self.assertTrue(conn.execute(sa.select(CombatTechnique.access_reviewed)).scalar_one())
