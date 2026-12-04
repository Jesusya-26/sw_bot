"""Legacy source migration preserves immutable references and original files."""

import hashlib
import shutil
import unittest
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid4

from sqlalchemy import insert, select

from sw_bot.application.ports.documents import DocumentConflictError
from sw_bot.database.models import DossierSource, TelegramUser
from sw_bot.integrations.files.migration import migrate_documents
from tests.business.documents import MemoryDocumentStore
from tests.business.storage import SqlManager


class DocumentMigrationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.directory = Path("dist/refactor-minio/migration-tests").resolve() / uuid4().hex
        (self.directory / "documents").mkdir(parents=True)
        self.addCleanup(self.cleanup_directory)
        self.store = MemoryDocumentStore()
        self.key = uuid4().hex
        self.original = "Исходное досье".encode()
        self.path = self.directory / "documents" / f"{self.key}.bin"
        self.path.write_bytes(self.original)
        with self.manager.engine.begin() as connection:
            connection.execute(insert(TelegramUser).values(user_id=1, telegram_id=101))
            connection.execute(
                insert(DossierSource).values(
                    owner_user_id=1,
                    source_kind="txt",
                    file_name="досье.txt",
                    storage_key=self.key,
                    sha256=hashlib.sha256(self.original).hexdigest(),
                    byte_size=len(self.original),
                    extracted_text=self.original.decode(),
                )
            )

    def cleanup_directory(self):
        if not self.directory.resolve().is_relative_to(Path("dist/refactor-minio/migration-tests").resolve()):
            raise AssertionError("Unsafe migration fixture directory")
        shutil.rmtree(self.directory)

    async def test_preview_checks_originals_without_contacting_minio(self):
        self.store.initialize = AsyncMock()
        result = await migrate_documents(self.manager, self.store, self.directory)
        self.assertEqual((1, 0, len(self.original)), (result.checked, result.uploaded, result.byte_size))
        self.store.initialize.assert_not_awaited()
        self.assertEqual({}, self.store.objects)
        self.assertEqual(self.original, self.path.read_bytes())

    async def test_repeated_transfer_keeps_key_database_metadata_and_original(self):
        with self.manager.engine.connect() as connection:
            before = tuple(connection.execute(select(DossierSource)).one())
        for _ in range(2):
            result = await migrate_documents(self.manager, self.store, self.directory, apply=True)
            self.assertEqual(1, result.uploaded)
        self.assertEqual({self.key: self.original}, self.store.objects)
        with self.manager.engine.connect() as connection:
            self.assertEqual(before, tuple(connection.execute(select(DossierSource)).one()))
        self.assertEqual(self.original, self.path.read_bytes())

    async def test_corrupt_local_original_never_reaches_remote_storage(self):
        self.path.write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError, "checksum"):
            await migrate_documents(self.manager, self.store, self.directory, apply=True)
        self.assertEqual({}, self.store.objects)

    async def test_existing_different_remote_content_is_not_replaced(self):
        self.store.objects[self.key] = b"different"
        with self.assertRaises(DocumentConflictError):
            await migrate_documents(self.manager, self.store, self.directory, apply=True)
        self.assertEqual(b"different", await self.store.read(self.key))
        self.assertEqual(self.original, self.path.read_bytes())
