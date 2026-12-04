"""The in-memory adapter keeps the shared document storage contract."""

import unittest
from uuid import uuid4

from sw_bot.application.ports.documents import DocumentNotFoundError
from tests.business.documents import MemoryDocumentStore


class MemoryDocumentDeleteTests(unittest.IsolatedAsyncioTestCase):
    async def test_delete_removes_only_target_and_is_idempotent(self):
        store = MemoryDocumentStore()
        document = await store.put(b"remove", "source.txt")
        retained = await store.put(b"retain", "source.txt")

        await store.delete(document.storage_key)
        await store.delete(document.storage_key)
        await store.delete(uuid4().hex)

        with self.assertRaises(DocumentNotFoundError):
            await store.read(document.storage_key)
        self.assertEqual(b"retain", await store.read(retained.storage_key))

    async def test_delete_rejects_invalid_keys_without_removing_objects(self):
        store = MemoryDocumentStore()
        document = await store.put(b"retain", "source.txt")

        for key in ("../escape", "A" * 32, "", "/" + uuid4().hex):
            with self.subTest(key=key), self.assertRaises(ValueError):
                await store.delete(key)

        self.assertEqual(b"retain", await store.read(document.storage_key))
