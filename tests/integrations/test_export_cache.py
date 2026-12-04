"""Generated exports have bounded integrity checks and an isolated deletable namespace."""

import hashlib
import os
import secrets
import unittest
from io import BytesIO

from minio import Minio

from sw_bot.application.ports.exports import CachedExport
from sw_bot.integrations.files.export_cache import MinioExportCache


class Response(BytesIO):
    def __init__(self, data, metadata):
        super().__init__(data)
        self.headers = {"content-length": str(len(data)), **{"x-amz-meta-" + k: v for k, v in metadata.items()}}

    def release_conn(self):
        pass


class MinioMemoryClient:
    def __init__(self):
        self.objects = {}

    def put_object(self, bucket, key, data, length, **kwargs):
        self.objects[bucket, key] = (data.read(length), kwargs["metadata"])

    def get_object(self, bucket, key):
        data, metadata = self.objects[bucket, key]
        return Response(data, metadata)

    def remove_object(self, bucket, key):
        self.objects.pop((bucket, key), None)


class MinioExportCacheTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = MinioMemoryClient()
        self.cache = MinioExportCache(client=self.client, bucket="private")

    async def test_roundtrip_and_deletion_never_touch_uploaded_sources(self):
        self.client.objects["private", "documents/original"] = (b"original", {})
        entry = CachedExport(b"generated", "a" * 64, hashlib.sha256(b"generated").hexdigest())
        await self.cache.write(7, "pdf", entry)
        self.assertEqual(await self.cache.read(7, "pdf"), entry)
        await self.cache.delete(7, "pdf")
        self.assertEqual(set(self.client.objects), {("private", "documents/original")})

    async def test_invalid_identifiers_cannot_escape_export_prefix(self):
        for character_id, format in ((0, "pdf"), (True, "pdf"), (7, "../documents/source")):
            with self.subTest(character_id=character_id, format=format), self.assertRaises(ValueError):
                await self.cache.delete(character_id, format)
        self.assertEqual(self.client.objects, {})

    async def test_malformed_metadata_is_discarded_instead_of_served(self):
        self.client.objects["private", "exports/7/pdf"] = (b"bad", {"signature": "wrong"})
        self.assertIsNone(await self.cache.read(7, "pdf"))
        self.assertEqual(self.client.objects, {})


@unittest.skipUnless(os.getenv("SW_TEST_MINIO_ENDPOINT"), "Real MinIO endpoint is not configured")
class RealExportCacheTests(unittest.IsolatedAsyncioTestCase):
    async def test_verified_cache_roundtrip_and_removal_on_real_minio(self):
        client = Minio(
            os.environ["SW_TEST_MINIO_ENDPOINT"],
            access_key=os.environ["SW_TEST_MINIO_ACCESS_KEY"],
            secret_key=os.environ["SW_TEST_MINIO_SECRET_KEY"],
            secure=os.getenv("SW_TEST_MINIO_SECURE", "false").lower() == "true",
        )
        cache = MinioExportCache(client=client, bucket=os.environ["SW_TEST_MINIO_BUCKET"])
        character_id = secrets.randbelow(2**62) + 1
        content = "Полный экспорт досье".encode("utf-8")
        entry = CachedExport(content, "c" * 64, hashlib.sha256(content).hexdigest())
        try:
            self.assertIsNone(await cache.read(character_id, "txt"))
            await cache.write(character_id, "txt", entry)
            self.assertEqual(await cache.read(character_id, "txt"), entry)
        finally:
            await cache.delete(character_id, "txt")
        self.assertIsNone(await cache.read(character_id, "txt"))
