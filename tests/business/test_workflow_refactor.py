"""Regression checks for connection-scoped workflow composition."""

import unittest
from contextlib import asynccontextmanager

import sqlalchemy as sa

from sw_bot.application.errors import ConflictError
from sw_bot.application.operations import OperationFactory
from sw_bot.database.models import (
    ApprovedDossier,
    Character,
    DossierSource,
    Request,
    RequestPayload,
    TelegramUser,
    Village,
    VillageAdmin,
    WorkflowDraft,
)
from sw_bot.modules.dossiers.service import DossierImportService
from sw_bot.modules.workflow.access import load_request_context
from sw_bot.modules.workflow.queries import find_submission_retry, load_request_view
from sw_bot.modules.workflow.service import WorkflowService
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business.documents import MemoryDocumentStore
from tests.business.registration import seed_approved_registration
from tests.business.storage import SqlManager


class ConnectionScopedWorkflowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.operations = OperationFactory(self.manager)
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(TelegramUser), [dict(user_id=1, telegram_id=101), dict(user_id=2, telegram_id=102)]
            )
            connection.execute(
                sa.insert(Village),
                [dict(village_id=7, code="leaf", name="Leaf"), dict(village_id=8, code="mist", name="Mist")],
            )
            connection.execute(sa.insert(VillageAdmin).values(user_id=2, village_id=7))
            connection.execute(
                sa.insert(Request).values(
                    request_id=21,
                    request_type="character_profile",
                    submitter_user_id=1,
                    subject_village_id=7,
                    submission_key="import-21",
                )
            )
            connection.execute(
                sa.insert(Character).values(
                    character_id=11,
                    user_id=1,
                    name="Player",
                    village_id=7,
                    creation_request_id=21,
                    status="active",
                    is_active=True,
                )
            )

    async def test_import_context_uses_created_characters_current_village(self):
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(Character).values(village_id=8))
        async with self.operations.by_telegram_id(101) as operation:
            context = await load_request_context(operation.connection, operation.actor, 21)
            self.assertEqual(11, context["resolved_character_id"])
            self.assertEqual(8, context["current_village_id"])
            self.assertEqual(1, context["owner_user_id"])
        async with self.operations.by_telegram_id(102) as operation:
            with self.assertRaises(AccessDeniedError):
                await load_request_context(operation.connection, operation.actor, 21)

    async def test_retry_reauthorizes_existing_request_in_same_operation(self):
        # A submitted request belongs to its current subject; being its submitter is insufficient.
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(Request).values(submitter_user_id=2, submission_key="admin-import"))
            connection.execute(sa.update(Character).values(village_id=8))
        async with self.operations.by_telegram_id(102) as operation:
            with self.assertRaises(AccessDeniedError):
                await find_submission_retry(operation.connection, operation.actor, "admin-import", "character_profile")

    async def test_view_filters_submitted_approved_and_nested_effects_by_current_scope(self):
        effects = [
            {"kind": "wallet", "character_id": 11, "amount_ryo": 5},
            {"kind": "wallet", "character_id": 12, "amount_ryo": 7},
        ]
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(Character).values(
                    character_id=12, user_id=2, name="Other", village_id=8, status="active", is_active=True
                )
            )
            connection.execute(
                sa.insert(Request).values(
                    request_id=22,
                    request_type="manual_adjustment",
                    submitter_user_id=2,
                    subject_character_id=11,
                    subject_village_id=7,
                    submission_key="effects-22",
                    submitter_comment="Shared reward",
                )
            )
            connection.execute(
                sa.insert(RequestPayload).values(request_id=22, schema_version=1, snapshot={"effects": effects})
            )
            connection.execute(
                sa.insert(ApprovedDossier).values(
                    request_id=22, schema_version=1, snapshot={"effects": effects, "snapshot": {"effects": effects}}
                )
            )
        async with self.operations.by_telegram_id(101) as operation:
            context = await load_request_context(operation.connection, operation.actor, 22)
            view = await load_request_view(operation.connection, context, viewer=operation.actor)
            for projected in (view.payload["effects"], view.effects, view.reviewed_payload["effects"]):
                self.assertEqual([11], [effect["character_id"] for effect in projected])
        with self.manager.engine.connect() as connection:
            submitted = connection.execute(sa.select(RequestPayload.snapshot)).scalar_one()
            self.assertEqual([11, 12], [effect["character_id"] for effect in submitted["effects"]])

    async def test_source_upload_rechecks_draft_after_remote_io_without_holding_transaction(self):
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(TelegramUser).values(user_id=3, telegram_id=103))
            registration_id = seed_approved_registration(connection, owner_user_id=3, village_id=7, reviewer_user_id=2)
            connection.execute(
                sa.insert(WorkflowDraft).values(
                    draft_id=31,
                    owner_user_id=3,
                    draft_kind="import",
                    step="collecting",
                    payload={"source_ids": [], "registration_request_id": registration_id},
                )
            )
        active_connections = []
        original_transaction = self.manager.transaction

        @asynccontextmanager
        async def tracked_transaction():
            async with original_transaction() as connection:
                active_connections.append(connection)
                try:
                    yield connection
                finally:
                    active_connections.pop()

        self.manager.transaction = tracked_transaction
        test = self

        class ClosingStore(MemoryDocumentStore):
            async def put(self, content, filename, *, storage_key=None):
                test.assertEqual([], active_connections)
                stored = await super().put(content, filename, storage_key=storage_key)
                with test.manager.engine.begin() as connection:
                    connection.execute(
                        sa.update(WorkflowDraft).where(WorkflowDraft.draft_id == 31).values(is_closed=True)
                    )
                return stored

        store = ClosingStore()
        service = DossierImportService(self.operations, store)
        with self.assertRaises(ConflictError):
            await service.add_source(telegram_id=103, draft_id=31, text="Name: Player", expected_revision=1)
        self.assertEqual(1, len(store.objects))
        with self.manager.engine.connect() as connection:
            self.assertEqual(0, connection.execute(sa.select(sa.func.count()).select_from(DossierSource)).scalar_one())

    async def test_review_responses_filter_immutable_effects_after_a_target_leaves_scope(self):
        effects = [
            {"kind": "wallet", "character_id": 11, "amount_ryo": 5},
            {"kind": "wallet", "character_id": 12, "amount_ryo": 999},
        ]
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(TelegramUser).values(user_id=3, telegram_id=103))
            connection.execute(
                sa.insert(Character).values(
                    character_id=12,
                    user_id=3,
                    name="Transferred",
                    village_id=8,
                    status="active",
                    is_active=True,
                )
            )
            connection.execute(
                sa.insert(Request).values(
                    request_id=22,
                    request_type="manual_adjustment",
                    submitter_user_id=3,
                    subject_character_id=11,
                    subject_village_id=7,
                    submission_key="shared-reward",
                    submitter_comment="Reward",
                )
            )
            connection.execute(
                sa.insert(RequestPayload).values(
                    request_id=22,
                    schema_version=1,
                    snapshot={"effects": effects},
                )
            )
        workflow = WorkflowService(self.operations)
        saved = await workflow.save_review_draft(telegram_id=102, request_id=22, effects=[])
        preview = await workflow.preview_decision(telegram_id=102, request_id=22)
        for snapshot in (saved.payload["snapshot"], preview.snapshot, preview.after):
            self.assertEqual([11], [effect["character_id"] for effect in snapshot["effects"]])
        self.assertTrue(preview.can_approve)
        with self.manager.engine.connect() as connection:
            stored = connection.execute(
                sa.select(WorkflowDraft.payload).where(WorkflowDraft.draft_kind == "review")
            ).scalar_one()
        self.assertEqual([11, 12], [effect["character_id"] for effect in stored["snapshot"]["effects"]])
