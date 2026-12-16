"""Account membership is current, auditable and independent of administrative roles."""

import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business.storage import SqlManager


class ShinobipassTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from sw_bot.modules.shinobipass.service import ShinobipassService

        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.operations = OperationFactory(self.manager)
        self.service = ShinobipassService(self.operations)
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.TelegramUser),
                [{"user_id": n, "telegram_id": 100 + n, "is_superadmin": n == 3} for n in range(1, 6)],
            )
            connection.execute(sa.insert(db.Village).values(village_id=1, code="leaf", name="Leaf"))
            connection.execute(sa.insert(db.VillageAdmin).values(user_id=2, village_id=1))
            connection.execute(
                sa.update(db.TelegramUser).where(db.TelegramUser.user_id == 4).values(is_questionnaire_reviewer=True)
            )
            connection.execute(
                sa.insert(db.Character).values(character_id=11, user_id=1, name="Aki", village_id=1, status="active")
            )

    async def grant(self, *, user_id=1, days=30, key="grant-1", telegram_id=103):
        return await self.service.grant(
            telegram_id=telegram_id,
            user_id=user_id,
            days=days,
            reason="Подтверждено администратором",
            operation_key=key,
        )

    async def test_sway_timer_gate_releases_and_outbox(self):
        from sw_bot.modules.notifications.service import NotificationService
        from sw_bot.modules.shinobipass import publications

        service = self.service.content
        worker = NotificationService(self.manager)

        async def allowed(uid):
            return await service.feature_available(telegram_id=100 + uid, feature_key="sway")

        self.assertTrue(await allowed(3))
        self.assertFalse(await allowed(2))
        when = datetime.now(timezone.utc) + timedelta(days=1)
        fields = dict(
            telegram_id=103,
            title="SWAY",
            body="Привет",
            kind="early_access",
            feature_key="sway",
            operation_key="sway-pass",
            publish_at=when.isoformat(),
            audience="pass",
        )
        post = await service.publish(**fields)
        cid = post["content_id"]
        await service.publish(**fields)
        self.assertFalse(await allowed(2))
        self.assertEqual(await service.list(telegram_id=102), [])
        with self.assertRaises(ApplicationValidationError):
            await service.get(telegram_id=102, content_id=cid)
        with self.assertRaises(ApplicationValidationError):
            await service.release(telegram_id=103, content_id=cid)
        self.assertFalse(await worker.claim_batch())
        await self.grant()
        with self.manager.engine.begin() as conn:
            conn.execute(sa.update(db.ShinobipassContent).values(publish_at=when - timedelta(days=2)))
            conn.execute(sa.update(db.TelegramUser).where(db.TelegramUser.user_id == 5).values(is_blocked=True))
        self.assertTrue(await allowed(1))
        self.assertTrue(await allowed(2))
        self.assertFalse(await allowed(4))
        jobs = [job for job in await worker.claim_batch() if job.event_type == publications.EVENT]
        self.assertEqual({job.telegram_id for job in jobs}, {101, 102, 103})
        delivered = []

        async def sender(job):
            delivered.append(job.payload["body"])

        with self.manager.engine.begin() as conn:
            conn.execute(sa.delete(db.ShinobipassMembership))
        for job in jobs:
            await worker.deliver(job, sender)
        self.assertEqual(delivered, ["Привет", "Привет"])
        self.assertFalse(await allowed(1))
        await service.release(telegram_id=103, content_id=cid)
        self.assertTrue(await allowed(4))
        self.assertEqual([j.telegram_id for j in await worker.claim_batch()], [104])
        await service.remove(telegram_id=103, content_id=cid)
        self.assertFalse(await allowed(2))
        self.assertTrue(await allowed(3))
        await service.publish(**{**fields, "operation_key": "admin-sway", "publish_at": None, "audience": "admins"})
        self.assertEqual(await service.list(telegram_id=104), [])
        self.assertEqual({j.telegram_id for j in await worker.claim_batch()}, {102, 103})

    async def test_cancelled_timer_and_public_post(self):
        from sw_bot.modules.notifications.service import NotificationService

        worker = NotificationService(self.manager)
        service = self.service.content
        fields = dict(
            telegram_id=103, title="🌿", body="Привет", kind="exclusive", audience="all", operation_key="notice"
        )
        with self.assertRaises(ApplicationValidationError):
            await service.publish(**fields, publish_at="2000-01-01T10:00:00+03:00")
        with self.assertRaises(ApplicationValidationError):
            await service.publish(**fields, entities=[dict(type="bold", offset=1, length=1)])
        post = await service.publish(**fields, publish_at="2099-01-01T10:00:00+03:00")
        await service.remove(telegram_id=103, content_id=post["content_id"])
        with self.manager.engine.begin() as conn:
            conn.execute(sa.update(db.ShinobipassContent).values(publish_at=None))
        self.assertFalse(await worker.claim_batch())
        await service.publish(**{**fields, "operation_key": "public"})
        self.assertEqual(len(await worker.claim_batch()), 5)
        self.assertFalse((await service.list(telegram_id=101))[0]["locked"])

    async def test_free_account_and_current_administrators(self):
        self.assertFalse((await self.service.status(telegram_id=101)).active)
        for telegram_id in (102, 103):
            status = await self.service.status(telegram_id=telegram_id)
            self.assertTrue(status.active)
            self.assertEqual("administrator", status.source)
        self.assertFalse((await self.service.status(telegram_id=104)).active)

    async def test_manual_term_is_extended_once_and_audited(self):
        first = await self.grant()
        self.assertTrue(first.active)
        repeated = await self.grant()
        self.assertEqual(first.expires_at, repeated.expires_at)
        renewed = await self.grant(days=10, key="grant-2")
        self.assertEqual(first.expires_at + timedelta(days=10), renewed.expires_at)
        with self.manager.engine.begin() as connection:
            self.assertEqual(
                2, connection.execute(sa.select(sa.func.count()).select_from(db.ShinobipassAction)).scalar()
            )

    async def test_reused_operation_key_must_match_original_command(self):
        await self.grant()
        with self.assertRaises(ConflictError):
            await self.grant(user_id=5)
        with self.assertRaises(ConflictError):
            await self.grant(days=60)

    async def test_access_changes_enqueue_durable_roles_and_terms_once(self):
        from sw_bot.modules.administration.service import AdministrationService
        from sw_bot.modules.notifications.service import NotificationService

        service = NotificationService(self.manager)
        admin = AdministrationService(self.operations)
        for _ in range(2):
            await admin.grant_village_admin(telegram_id=103, user_id=5, village_id=1)
        term = await self.grant()
        await self.grant()
        await service.schedule_current_terms()
        with self.manager.engine.connect() as connection:
            expiry = connection.execute(
                sa.select(db.NotificationOutbox.available_at).where(
                    db.NotificationOutbox.event_type == "shinobipass_expired"
                )
            ).scalar_one()
        self.assertEqual(term.expires_at, expiry.replace(tzinfo=timezone.utc))
        delivered = []

        async def send(job):
            delivered.append(job.event_type)

        await service.run_once(send)
        self.assertEqual(["admin_granted", "shinobipass_granted"], delivered)
        await self.service.revoke(telegram_id=103, user_id=1, reason="Отмена", operation_key="revoke")
        await service.run_once(send)
        self.assertEqual("shinobipass_revoked", delivered[-1])
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.NotificationOutbox)
                .where(db.NotificationOutbox.event_type == "shinobipass_expired")
                .values(available_at=datetime(2000, 1, 1, tzinfo=timezone.utc))
            )
        self.assertEqual(0, await service.run_once(send))

    async def test_expiry_worker_delivers_once_for_existing_terms_but_preserves_role_access(self):
        from sw_bot.modules.notifications.service import NotificationService

        service = NotificationService(self.manager)
        deadline = datetime.now(timezone.utc) + timedelta(days=1)
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.ShinobipassMembership),
                [{"user_id": user_id, "expires_at": deadline} for user_id in (1, 2)],
            )
        await service.schedule_current_terms()
        await service.schedule_current_terms()
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.NotificationOutbox).values(available_at=datetime(2000, 1, 1, tzinfo=timezone.utc))
            )
        delivered = []

        async def send(job):
            delivered.append((job.telegram_id, job.event_type))

        with patch("sw_bot.modules.shinobipass.access.utcnow", return_value=deadline + timedelta(seconds=1)):
            self.assertEqual(1, await service.run_once(send))
            self.assertEqual(0, await service.run_once(send))
        self.assertEqual([(101, "shinobipass_expired")], delivered)

    async def test_only_superadmin_can_manage_or_inspect_another_membership(self):
        for telegram_id in (101, 102, 104):
            with self.assertRaises(AccessDeniedError):
                await self.grant(telegram_id=telegram_id)
        with self.assertRaises(AccessDeniedError):
            await self.service.status(telegram_id=101, user_id=2)
        self.assertTrue((await self.service.status(telegram_id=103, user_id=2)).active)

    async def test_expiration_revocation_and_revocation_retry(self):
        await self.grant()
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.ShinobipassMembership).values(expires_at=datetime.now(timezone.utc) - timedelta(seconds=1))
            )
        self.assertFalse((await self.service.status(telegram_id=101)).active)
        await self.grant(key="renew")
        await self.service.revoke(telegram_id=103, user_id=1, reason="Отмена", operation_key="revoke")
        self.assertFalse((await self.service.status(telegram_id=101)).active)
        await self.grant(key="new-term")
        await self.service.revoke(telegram_id=103, user_id=1, reason="Отмена", operation_key="revoke")
        self.assertTrue((await self.service.status(telegram_id=101)).active)

    async def test_role_removal_preserves_an_independently_granted_term(self):
        await self.grant(user_id=2)
        with self.manager.engine.begin() as connection:
            connection.execute(sa.delete(db.VillageAdmin).where(db.VillageAdmin.user_id == 2))
        status = await self.service.status(telegram_id=102)
        self.assertTrue(status.active)
        self.assertEqual("membership", status.source)
        await self.service.revoke(telegram_id=103, user_id=2, reason="Отмена", operation_key="revoke-admin")
        self.assertFalse((await self.service.status(telegram_id=102)).active)

    async def test_role_removal_without_term_and_blocked_accounts(self):
        with self.manager.engine.begin() as connection:
            connection.execute(sa.delete(db.VillageAdmin).where(db.VillageAdmin.user_id == 2))
        self.assertFalse((await self.service.status(telegram_id=102)).active)
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.TelegramUser)
                .where(db.TelegramUser.user_id == 2)
                .values(is_blocked=True, is_superadmin=True)
            )
        self.assertFalse((await self.service.status(telegram_id=103, user_id=2)).active)

    async def test_invalid_terms_are_rejected(self):
        for days in (0, -1, 3651, True, "30"):
            with self.assertRaises(ApplicationValidationError):
                await self.grant(days=days)

    async def test_priority_precedes_fifo_before_pagination_and_expires(self):
        from sw_bot.modules.workflow.queries import RequestQueries

        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.Request),
                [
                    {
                        "request_id": n,
                        "request_type": "manual_adjustment",
                        "subject_village_id": 1,
                        "submitter_user_id": user,
                        "submitter_comment": "test",
                    }
                    for n, user in ((1, 1), (2, 5), (3, 5), (4, 1))
                ],
            )
        await self.grant(user_id=5)
        queries = RequestQueries(self.operations)
        rows = await queries.list_review_queue(telegram_id=102)
        self.assertEqual([2, 3, 1, 4], [row.request_id for row in rows])
        page = await queries.list_review_queue(telegram_id=102, limit=2, offset=1)
        self.assertEqual([3, 1], [row.request_id for row in page])
        self.assertEqual(4, await queries.count_review_queue(telegram_id=102))
        await self.service.revoke(telegram_id=103, user_id=5, reason="Отмена", operation_key="remove-priority")
        rows = await queries.list_review_queue(telegram_id=102)
        self.assertEqual([1, 2, 3, 4], [row.request_id for row in rows])

    def attachment_service(self):
        from sw_bot.modules.attachments.service import AttachmentService
        from tests.services.test_attachments import MemoryDocuments

        store = MemoryDocuments()
        return AttachmentService(self.operations, store), store

    async def upload_image(self, service, *, key="first", telegram_id=101):
        from tests.services.test_attachments import PNG

        return await service.upload(
            telegram_id=telegram_id,
            target_kind="character",
            target_id=11,
            content=PNG,
            filename="photo.png",
            submission_key=key,
        )

    async def test_free_allowance_is_one_real_image_and_no_optional_files(self):
        attachments, _store = self.attachment_service()
        first = await self.upload_image(attachments)
        self.assertTrue(first.is_main)
        self.assertEqual(first.attachment_id, (await self.upload_image(attachments)).attachment_id)
        with self.assertRaises(ApplicationValidationError):
            await self.upload_image(attachments, key="second")
        with self.assertRaises(ApplicationValidationError):
            await attachments.upload(
                telegram_id=101,
                target_kind="character",
                target_id=11,
                content=b"optional file",
                filename="notes.txt",
                submission_key="file",
            )
        await attachments.delete(telegram_id=101, attachment_id=first.attachment_id)
        self.assertTrue((await self.upload_image(attachments, key="replacement")).is_main)

    async def test_failed_preview_can_be_cancelled_and_retried_from_a_new_conversation(self):
        from sw_bot.application.ports.documents import DocumentStorageError

        attachments, store = self.attachment_service()
        store.fail_put = True
        with self.assertRaises(DocumentStorageError):
            await self.upload_image(attachments)
        page = await attachments.list_for_target(telegram_id=101, target_kind="character", target_id=11)
        self.assertEqual((), page.items)
        self.assertEqual(1, page.pending_count)
        self.assertEqual(0, await attachments.cancel_pending(telegram_id=102, target_kind="character", target_id=11))
        self.assertEqual(1, await attachments.cancel_pending(telegram_id=101, target_kind="character", target_id=11))
        store.fail_put = False
        self.assertTrue((await self.upload_image(attachments, key="new-conversation")).is_main)

    async def test_membership_and_admin_uploads_keep_downloads_after_expiry(self):
        attachments, _store = self.attachment_service()
        await self.grant()
        first = await self.upload_image(attachments)
        second = await self.upload_image(attachments, key="second")
        file = await attachments.upload(
            telegram_id=101,
            target_kind="character",
            target_id=11,
            content=b"notes",
            filename="notes.txt",
            submission_key="file",
        )
        await self.service.revoke(telegram_id=103, user_id=1, reason="Отмена", operation_key="end-uploads")
        self.assertEqual(
            b"notes", (await attachments.download(telegram_id=101, attachment_id=file.attachment_id)).content
        )
        self.assertEqual(
            second.attachment_id,
            (await attachments.get(telegram_id=101, attachment_id=second.attachment_id)).attachment_id,
        )
        with self.assertRaises(ApplicationValidationError):
            await self.upload_image(attachments, key="third")
        await self.upload_image(attachments, key="admin-upload", telegram_id=102)
        self.assertTrue(first.is_main)

    async def test_upload_rechecks_expired_access_after_external_io(self):
        attachments, store = self.attachment_service()
        await self.grant()
        await self.upload_image(attachments)

        def expire():
            with self.manager.engine.begin() as connection:
                connection.execute(
                    sa.update(db.ShinobipassMembership).values(
                        expires_at=datetime.now(timezone.utc) - timedelta(seconds=1)
                    )
                )

        store.after_put = expire
        with self.assertRaises(ApplicationValidationError):
            await self.upload_image(attachments, key="expired-during-put")

    async def test_appearance_is_owner_scoped_and_survives_expiry(self):
        appearance = self.service.appearance
        with self.assertRaises(ApplicationValidationError):
            await appearance.set(telegram_id=101, character_id=11, theme="scroll", title="Путь", tagline="Моя история")
        await self.grant()
        await appearance.set(telegram_id=101, character_id=11, theme="scroll", title="Путь", tagline="Моя история")
        self.assertEqual("scroll", (await appearance.get(telegram_id=102, character_id=11))["theme"])
        with self.assertRaises(AccessDeniedError):
            await appearance.set(telegram_id=102, character_id=11, theme="shadow", title="", tagline="")
        with self.assertRaises(AccessDeniedError):
            await appearance.get(telegram_id=105, character_id=11)
        await self.service.revoke(telegram_id=103, user_id=1, reason="Отмена", operation_key="end-style")
        self.assertIsNone(await appearance.get(telegram_id=101, character_id=11))
        await self.grant(key="restore-style")
        self.assertEqual("Моя история", (await appearance.get(telegram_id=101, character_id=11))["tagline"])

    async def test_content_is_private_until_explicit_early_feature_release(self):
        content = self.service.content
        post = await content.publish(
            telegram_id=103,
            title="Новая фича",
            body="Тестовый доступ",
            kind="early_access",
            feature_key="new_gallery",
            operation_key="post-1",
        )
        duplicate = await content.publish(
            telegram_id=103,
            title="Новая фича",
            body="Тестовый доступ",
            kind="early_access",
            feature_key="new_gallery",
            operation_key="post-1",
        )
        self.assertEqual(post["content_id"], duplicate["content_id"])
        teaser = (await content.list(telegram_id=101))[0]
        self.assertTrue(teaser["locked"])
        self.assertNotIn("body", teaser)
        with self.assertRaises(ApplicationValidationError):
            await content.get(telegram_id=101, content_id=post["content_id"])
        self.assertFalse(await content.feature_available(telegram_id=101, feature_key="new_gallery"))
        await self.grant()
        self.assertEqual("Тестовый доступ", (await content.get(telegram_id=101, content_id=post["content_id"]))["body"])
        self.assertTrue(await content.feature_available(telegram_id=101, feature_key="new_gallery"))
        await self.service.revoke(telegram_id=103, user_id=1, reason="Отмена", operation_key="end-content")
        self.assertFalse(await content.feature_available(telegram_id=101, feature_key="new_gallery"))
        await content.release(telegram_id=103, content_id=post["content_id"])
        self.assertEqual("Тестовый доступ", (await content.get(telegram_id=101, content_id=post["content_id"]))["body"])
        self.assertTrue(await content.feature_available(telegram_id=101, feature_key="new_gallery"))
        self.assertFalse(await content.feature_available(telegram_id=101, feature_key="unknown"))
        await content.remove(telegram_id=103, content_id=post["content_id"])
        self.assertEqual([], await content.list(telegram_id=101))
        self.assertFalse(await content.feature_available(telegram_id=101, feature_key="new_gallery"))

    async def test_publication_and_release_require_superadmin(self):
        for telegram_id in (101, 102, 104):
            with self.assertRaises(AccessDeniedError):
                await self.service.content.publish(
                    telegram_id=telegram_id,
                    title="Текст",
                    body="Содержание",
                    kind="exclusive",
                    operation_key="forbidden",
                )
        post = await self.service.content.publish(
            telegram_id=103, title="Текст", body="Содержание", kind="exclusive", operation_key="exclusive"
        )
        with self.assertRaises(AccessDeniedError):
            await self.service.content.remove(telegram_id=102, content_id=post["content_id"])
        with self.assertRaises(ApplicationValidationError):
            await self.service.content.release(telegram_id=103, content_id=post["content_id"])
