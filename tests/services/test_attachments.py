"""Attachments keep private bytes behind current card access and durable upload state."""

# SQLAlchemy's SQL function namespace is generated dynamically.
# pylint: disable=not-callable

import base64
import hashlib
import inspect
import unittest
from datetime import datetime, timedelta, timezone
from io import BytesIO

import sqlalchemy as sa
from PIL import Image

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.application.operations import OperationFactory
from sw_bot.application.ports.documents import (
    DocumentIntegrityError,
    DocumentNotFoundError,
    DocumentStorageError,
    StoredDocument,
)
from sw_bot.database import models as db
from sw_bot.shared.errors.common import AccessDeniedError, EntityNotFoundById
from tests.business.storage import SqlManager

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGNgYGAAAAAEAAH2FzhVAAAAAElFTkSuQmCC")


class MemoryDocuments:
    """Model immutable storage and external failures without replacing application SQL."""

    def __init__(self):
        self.objects = {}
        self.fail_put = False
        self.fail_delete = False
        self.after_put = None
        self.before_put = None
        self.after_read = None
        self.read_error = None

    async def put(self, content, filename, *, storage_key=None):
        if self.fail_put:
            raise DocumentStorageError()
        if self.before_put:
            result = self.before_put()
            if inspect.isawaitable(result):
                await result
        previous = self.objects.setdefault(storage_key, content)
        if previous != content:
            raise AssertionError("Immutable storage key overwritten")
        if self.after_put:
            self.after_put()
        return StoredDocument(storage_key, hashlib.sha256(content).hexdigest(), len(content), filename)

    async def read(self, storage_key, *, expected_sha256=None):
        if self.read_error:
            raise self.read_error
        content = self.objects[storage_key]
        if expected_sha256 and hashlib.sha256(content).hexdigest() != expected_sha256:
            raise DocumentStorageError()
        if self.after_read:
            self.after_read()
        return content

    async def delete(self, storage_key):
        if self.fail_delete:
            raise DocumentStorageError()
        self.objects.pop(storage_key, None)


class AttachmentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from sw_bot.modules.attachments.service import AttachmentService  # pylint: disable=import-outside-toplevel

        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.store = MemoryDocuments()
        self.service = AttachmentService(OperationFactory(self.manager), self.store)
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.TelegramUser),
                [{"user_id": n, "telegram_id": 100 + n, "is_superadmin": n == 3} for n in range(1, 6)],
            )
            connection.execute(
                sa.insert(db.Village),
                [{"village_id": n, "code": str(n), "name": f"Village {n}"} for n in (1, 2)],
            )
            connection.execute(sa.insert(db.VillageAdmin).values(user_id=2, village_id=1))
            # These storage regressions intentionally exercise a member's multi-file gallery.
            connection.execute(
                sa.insert(db.ShinobipassMembership).values(
                    user_id=1, expires_at=datetime.now(timezone.utc) + timedelta(days=30)
                )
            )
            connection.execute(
                sa.insert(db.Character),
                [
                    {"character_id": 11, "user_id": 1, "name": "Own", "village_id": 1, "status": "active"},
                    {"character_id": 12, "user_id": 4, "name": "Other", "village_id": 1, "status": "active"},
                    {"character_id": 13, "user_id": 5, "name": "Foreign", "village_id": 2, "status": "active"},
                ],
            )
            connection.execute(sa.insert(db.BuildingType).values(building_type_id=1, code="entertainment", name="Park"))
            connection.execute(
                sa.insert(db.VillageBuilding),
                [
                    {
                        "village_building_id": n,
                        "village_id": 1,
                        "building_type_id": 1,
                        "name": f"Building {n}",
                        "status": "active" if n == 21 else "archived",
                    }
                    for n in (21, 22)
                ],
            )

    async def upload(self, *, content=PNG, filename="photo.png", key="upload", telegram_id=101, **kwargs):
        return await self.service.upload(
            telegram_id=telegram_id,
            target_kind=kwargs.pop("target_kind", "character"),
            target_id=kwargs.pop("target_id", 11),
            content=content,
            filename=filename,
            submission_key=key,
            **kwargs,
        )

    async def test_owner_upload_roundtrip_main_selection_and_fallback(self):
        first = await self.upload()
        second = await self.upload(key="second")
        self.assertTrue(first.is_image)
        self.assertTrue(first.is_main)
        self.assertEqual("image/png", first.media_type)
        self.assertFalse(second.is_main)
        chosen = await self.service.set_main(telegram_id=101, attachment_id=second.attachment_id)
        self.assertTrue(chosen.is_main)
        main = await self.service.get_main(telegram_id=102, character_id=11)
        self.assertEqual(second.attachment_id, main.attachment.attachment_id)
        self.assertEqual(PNG, main.content)
        await self.service.delete(telegram_id=101, attachment_id=second.attachment_id)
        self.assertEqual(
            first.attachment_id,
            (await self.service.get_main(telegram_id=101, character_id=11)).attachment.attachment_id,
        )

    async def test_extension_spoof_and_svg_remain_downloadable_files(self):
        for index, content in enumerate((b"not a photo", b"<svg xmlns='http://www.w3.org/2000/svg'/>")):
            attachment = await self.upload(content=content, filename="../../spoof.png", key=str(index))
            self.assertFalse(attachment.is_image)
            self.assertFalse(attachment.is_main)
            self.assertEqual("application/octet-stream", attachment.media_type)
            self.assertEqual("spoof.png", attachment.file_name)
            self.assertEqual(
                content, (await self.service.download(telegram_id=101, attachment_id=attachment.attachment_id)).content
            )
            with self.assertRaises(ApplicationValidationError):
                await self.service.set_main(telegram_id=101, attachment_id=attachment.attachment_id)

    async def test_current_character_scope_controls_all_operations(self):
        attachment = await self.upload()
        for operation in (
            self.service.list_for_target(telegram_id=104, target_kind="character", target_id=11),
            self.service.download(telegram_id=104, attachment_id=attachment.attachment_id),
            self.service.delete(telegram_id=104, attachment_id=attachment.attachment_id),
            self.service.set_main(telegram_id=104, attachment_id=attachment.attachment_id),
        ):
            with self.assertRaises(AccessDeniedError):
                await operation
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.Character).where(db.Character.character_id == 11).values(village_id=2, status="archived")
            )
        with self.assertRaises(AccessDeniedError):
            await self.service.download(telegram_id=102, attachment_id=attachment.attachment_id)
        archived = await self.upload(key="archived")
        self.assertTrue(archived.is_image)
        self.assertEqual(
            PNG, (await self.service.download(telegram_id=103, attachment_id=attachment.attachment_id)).content
        )

    async def test_building_readers_follow_membership_and_only_admins_manage(self):
        attachment = await self.upload(telegram_id=102, target_kind="building", target_id=21)
        self.assertFalse(attachment.is_main)
        page = await self.service.list_for_target(telegram_id=101, target_kind="building", target_id=21)
        self.assertEqual("Building 21", page.target_name)
        self.assertEqual(1, page.village_id)
        self.assertFalse(page.can_manage)
        self.assertEqual(
            PNG, (await self.service.download(telegram_id=101, attachment_id=attachment.attachment_id)).content
        )
        with self.assertRaises(AccessDeniedError):
            await self.upload(target_kind="building", target_id=21, key="member")
        with self.assertRaises(AccessDeniedError):
            await self.service.download(telegram_id=105, attachment_id=attachment.attachment_id)
        archived = await self.upload(telegram_id=102, target_kind="building", target_id=22, key="archived")
        with self.assertRaises(AccessDeniedError):
            await self.service.download(telegram_id=101, attachment_id=archived.attachment_id)
        self.assertEqual(
            PNG, (await self.service.download(telegram_id=102, attachment_id=archived.attachment_id)).content
        )

    async def test_building_gallery_limit_does_not_block_arbitrary_files(self):
        for index in range(3):
            await self.upload(telegram_id=102, target_kind="building", target_id=21, key=str(index))
        with self.assertRaises(ApplicationValidationError):
            await self.upload(telegram_id=102, target_kind="building", target_id=21, key="fourth")
        document = await self.upload(
            telegram_id=102, target_kind="building", target_id=21, key="file", content=b"pdf", filename="paper.pdf"
        )
        self.assertFalse(document.is_image)

    async def test_character_gallery_limit_and_total_file_limit_include_pending_reservations(self):
        for index in range(20):
            await self.upload(key=str(index))
        with self.assertRaises(ApplicationValidationError):
            await self.upload(key="twenty-first")
        self.store.fail_put = True
        for index in range(80):
            with self.assertRaises(DocumentStorageError):
                await self.upload(key=f"file-{index}", content=b"arbitrary", filename="data.bin")
        self.store.fail_put = False
        with self.assertRaises(ApplicationValidationError):
            await self.upload(key="hundred-first", content=b"arbitrary", filename="data.bin")
        with self.manager.engine.connect() as connection:
            self.assertEqual(
                100, connection.execute(sa.select(sa.func.count()).select_from(db.Attachment)).scalar_one()
            )

    async def test_invalid_uploads_do_not_reserve_metadata_and_large_images_are_files(self):
        for content, filename in ((b"", "empty"), (b"x" * (10 * 1024 * 1024 + 1), "big.bin"), (b"x", "bad\nname")):
            with self.assertRaises(ApplicationValidationError):
                await self.upload(content=content, filename=filename)
        with self.manager.engine.connect() as connection:
            self.assertEqual(0, connection.execute(sa.select(sa.func.count()).select_from(db.Attachment)).scalar_one())
        buffer = BytesIO()
        with Image.new("1", (5000, 4001)) as image:
            image.save(buffer, format="PNG")
        attachment = await self.upload(content=buffer.getvalue(), filename="large.png")
        self.assertFalse(attachment.is_image)
        self.assertEqual("application/octet-stream", attachment.media_type)

    async def test_replayed_upload_is_durable_and_cannot_change_target_or_bytes(self):
        first = await self.upload()
        second = await self.upload()
        self.assertEqual(first.attachment_id, second.attachment_id)
        self.assertEqual(1, len(self.store.objects))
        with self.assertRaises(ConflictError):
            await self.upload(content=b"different")
        with self.assertRaises(ConflictError):
            await self.upload(target_id=12, telegram_id=101)

    async def test_failed_store_write_keeps_durable_retry_key_without_visible_attachment(self):
        self.store.fail_put = True
        with self.assertRaises(DocumentStorageError):
            await self.upload()
        page = await self.service.list_for_target(telegram_id=101, target_kind="character", target_id=11)
        self.assertEqual((), page.items)
        with self.manager.engine.connect() as connection:
            row = connection.execute(sa.select(db.Attachment)).mappings().one()
            self.assertEqual("pending", row["state"])
            key = row["storage_key"]
        self.store.fail_put = False
        attachment = await self.upload()
        self.assertEqual([key], list(self.store.objects))
        self.assertEqual(
            PNG, (await self.service.download(telegram_id=101, attachment_id=attachment.attachment_id)).content
        )

    async def test_permission_rechecked_after_external_storage_write(self):
        def transfer():
            with self.manager.engine.begin() as connection:
                connection.execute(sa.update(db.Character).where(db.Character.character_id == 11).values(village_id=2))

        self.store.after_put = transfer
        with self.assertRaises(AccessDeniedError):
            await self.upload(telegram_id=102)
        with self.manager.engine.connect() as connection:
            row = connection.execute(sa.select(db.Attachment)).mappings().one()
        self.assertEqual("deleted", row["state"])
        self.assertNotIn(row["storage_key"], self.store.objects)
        self.assertEqual(
            (), (await self.service.list_for_target(telegram_id=101, target_kind="character", target_id=11)).items
        )

    async def test_upload_cannot_resurrect_bytes_after_pending_deletion(self):
        async def delete_pending():
            with self.manager.engine.connect() as connection:
                attachment_id = connection.execute(sa.select(db.Attachment.attachment_id)).scalar_one()
            await self.service.delete(telegram_id=101, attachment_id=attachment_id)

        self.store.before_put = delete_pending
        with self.assertRaises(ConflictError):
            await self.upload()
        self.assertEqual({}, self.store.objects)
        with self.manager.engine.connect() as connection:
            self.assertEqual("deleted", connection.execute(sa.select(db.Attachment.state)).scalar_one())

    async def test_cleanup_expires_old_pending_uploads_without_touching_ready_files(self):
        self.store.fail_put = True
        with self.assertRaises(DocumentStorageError):
            await self.upload()
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.Attachment).values(created_at=datetime.now(timezone.utc) - timedelta(days=2))
            )
        self.store.fail_put = False
        ready = await self.upload(key="ready")
        self.assertEqual(1, await self.service.cleanup_deleted())
        self.assertEqual(1, len(self.store.objects))
        self.assertEqual(PNG, (await self.service.download(telegram_id=101, attachment_id=ready.attachment_id)).content)
        with self.assertRaises(ConflictError):
            await self.upload()

    async def test_transfer_during_download_is_rechecked_before_private_bytes_leave_service(self):
        attachment = await self.upload()

        def transfer():
            with self.manager.engine.begin() as connection:
                connection.execute(
                    sa.update(db.Character)
                    .where(db.Character.character_id == 11)
                    .values(user_id=2, village_id=2, is_active=False)
                )

        self.store.after_read = transfer
        with self.assertRaises(AccessDeniedError):
            await self.service.download(telegram_id=101, attachment_id=attachment.attachment_id)

    async def test_delete_is_hidden_before_external_cleanup_and_retried_safely(self):
        attachment = await self.upload()
        self.store.fail_delete = True
        await self.service.delete(telegram_id=101, attachment_id=attachment.attachment_id)
        with self.assertRaises(EntityNotFoundById):
            await self.service.download(telegram_id=101, attachment_id=attachment.attachment_id)
        self.assertEqual(1, len(self.store.objects))
        self.assertEqual(0, await self.service.cleanup_deleted())
        self.store.fail_delete = False
        self.assertEqual(1, await self.service.cleanup_deleted())
        self.assertEqual({}, self.store.objects)
        await self.service.delete(telegram_id=101, attachment_id=attachment.attachment_id)
        with self.assertRaises(ConflictError):
            await self.upload()

    async def test_missing_and_corrupt_objects_keep_storage_error_type_for_optional_preview_fallback(self):
        attachment = await self.upload()
        for error in (DocumentNotFoundError(), DocumentIntegrityError()):
            self.store.read_error = error
            with self.assertRaises(DocumentStorageError) as caught:
                await self.service.download(telegram_id=101, attachment_id=attachment.attachment_id)
            self.assertIn("Файл вложения", str(caught.exception))

    async def test_listing_filters_and_paginates_without_exposing_storage_keys(self):
        first = await self.upload()
        await self.upload(key="file", content=b"text", filename="notes.txt")
        await self.upload(key="last")
        page = await self.service.list_for_target(telegram_id=101, target_kind="character", target_id=11, limit=1)
        self.assertEqual([first.attachment_id], [item.attachment_id for item in page.items])
        self.assertTrue(page.has_more)
        self.assertEqual(first.attachment_id, page.next_cursor)
        self.assertTrue(page.can_manage)
        self.assertFalse(hasattr(first, "storage_key"))
        files = await self.service.list_for_target(telegram_id=101, target_kind="character", target_id=11, kind="file")
        self.assertEqual(["notes.txt"], [item.file_name for item in files.items])


if __name__ == "__main__":
    unittest.main()
