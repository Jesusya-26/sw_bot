"""Exercise document integrity and the MinIO SDK compatibility boundary."""

import asyncio
import hashlib
import os
import threading
import unittest
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from minio.error import MinioException, S3Error

from sw_bot.application.ports.documents import (
    MAX_DOCUMENT_BYTES,
    MAX_MODEL_BYTES,
    DocumentConflictError,
    DocumentIntegrityError,
    DocumentNotFoundError,
    DocumentStorageError,
)
from sw_bot.integrations.files.minio import MinioDocumentStore, _CreateOnlyMinio


def s3_error(code):
    return S3Error(
        response=None,
        code=code,
        message="provider detail containing secret-value",
        resource="/private",
        request_id="request",
        host_id="host",
    )


class FakeResponse(BytesIO):
    def __init__(self, content, *, metadata=None, advertised_size=None):
        super().__init__(content)
        self.headers = {"content-length": str(len(content) if advertised_size is None else advertised_size)}
        if metadata:
            self.headers["x-amz-meta-sha256"] = metadata
        self.released = False
        self.read_sizes = []

    def read(self, size=-1):
        self.read_sizes.append(size)
        return super().read(size)

    def release_conn(self):
        self.released = True


class FakeClient:
    def __init__(self):
        self.objects = {}
        self.lock = threading.Lock()
        self.responses = []
        self.thread_ids = []
        self.list_objects = Mock(return_value=iter(()))

    def put_object(self, bucket, name, content, length, **options):
        self.thread_ids.append(threading.get_ident())
        with self.lock:
            if name in self.objects:
                raise s3_error("PreconditionFailed")
            self.objects[name] = (content.read(length), options["metadata"]["sha256"])

    def get_object(self, bucket, name):
        self.thread_ids.append(threading.get_ident())
        try:
            content, metadata = self.objects[name]
        except KeyError:
            raise s3_error("NoSuchKey") from None
        response = FakeResponse(content, metadata=metadata)
        self.responses.append(response)
        return response

    def remove_object(self, bucket, name):
        self.thread_ids.append(threading.get_ident())
        with self.lock:
            self.objects.pop(name, None)


class MinioDocumentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = FakeClient()
        self.pool = Mock()
        self.client_patch = patch("sw_bot.integrations.files.minio._CreateOnlyMinio", return_value=self.client)
        self.pool_patch = patch("sw_bot.integrations.files.minio.urllib3.PoolManager", return_value=self.pool)
        self.client_patch.start()
        self.pool_patch.start()
        self.addCleanup(self.client_patch.stop)
        self.addCleanup(self.pool_patch.stop)
        self.store = MinioDocumentStore(
            endpoint="minio:9000", access_key="application", secret_key="secret-value", bucket="dossiers", secure=False
        )

    async def asyncTearDown(self):
        await self.store.aclose()

    async def test_constructor_performs_no_io_and_initialization_only_checks_bucket(self):
        self.client.list_objects.assert_not_called()
        await self.store.initialize()
        self.client.list_objects.assert_called_once_with("dossiers", prefix="documents/", recursive=True)
        self.assertNotIn("secret-value", repr(self.store))

    async def test_upload_round_trip_checks_database_hash_and_releases_response(self):
        content = "Исходное досье".encode()
        document = await self.store.put(content, r"C:\folder\досье.txt")
        self.assertRegex(document.storage_key, r"^[a-f0-9]{32}$")
        self.assertEqual("досье.txt", document.file_name)
        self.assertEqual(hashlib.sha256(content).hexdigest(), document.sha256)
        self.assertEqual(content, await self.store.read(document.storage_key, expected_sha256=document.sha256))
        self.assertTrue(self.client.responses[-1].closed)
        self.assertTrue(self.client.responses[-1].released)
        self.assertTrue(all(value != threading.get_ident() for value in self.client.thread_ids))

    async def test_model_limit_is_opt_in_for_writes_and_reads(self):
        content = b"x" * (MAX_DOCUMENT_BYTES + 1)
        with self.assertRaises(ValueError):
            await self.store.put(content, "large.bin")
        with patch.object(self.client, "put_object", wraps=self.client.put_object) as upload:
            document = await self.store.put(content, "large.glb", max_bytes=MAX_MODEL_BYTES)
            self.assertGreaterEqual(upload.call_args.kwargs["part_size"], len(content))
        key = document.storage_key
        with self.assertRaises(DocumentIntegrityError):
            await self.store.read(key)
        self.assertEqual(content, await self.store.read(key, max_bytes=MAX_MODEL_BYTES))
        retried = await self.store.put(content, "large.glb", storage_key=key, max_bytes=MAX_MODEL_BYTES)
        self.assertEqual(document, retried)

    async def test_delete_removes_only_target_and_is_idempotent(self):
        document = await self.store.put(b"remove", "source.txt")
        retained = await self.store.put(b"retain", "source.txt")

        await self.store.delete(document.storage_key)
        await self.store.delete(document.storage_key)
        await self.store.delete(uuid4().hex)

        with self.assertRaises(DocumentNotFoundError):
            await self.store.read(document.storage_key)
        self.assertEqual(b"retain", await self.store.read(retained.storage_key))
        self.assertTrue(all(value != threading.get_ident() for value in self.client.thread_ids))

    async def test_delete_treats_provider_missing_object_as_success(self):
        for code in ("NoSuchKey", "NoSuchObject"):
            with self.subTest(code=code):
                self.client.remove_object = Mock(side_effect=s3_error(code))
                await self.store.delete(uuid4().hex)

    async def test_delete_failure_keeps_bytes_for_retry_and_hides_provider_details(self):
        document = await self.store.put(b"pending deletion", "source.txt")
        remove = self.client.remove_object
        for error in (s3_error("AccessDenied"), s3_error("NoSuchBucket"), OSError("secret-value network failure")):
            with self.subTest(error=type(error).__name__):
                self.client.remove_object = Mock(side_effect=error)
                with self.assertRaises(DocumentStorageError) as raised:
                    await self.store.delete(document.storage_key)
                self.assertNotIn("secret-value", str(raised.exception))
                self.assertEqual(b"pending deletion", await self.store.read(document.storage_key))
        self.client.remove_object = remove

        await self.store.delete(document.storage_key)

        with self.assertRaises(DocumentNotFoundError):
            await self.store.read(document.storage_key)

    async def test_hash_mismatch_closes_response(self):
        document = await self.store.put(b"original", "source.txt")
        with self.assertRaises(DocumentIntegrityError):
            await self.store.read(document.storage_key, expected_sha256="0" * 64)
        self.assertTrue(self.client.responses[-1].closed)
        self.assertTrue(self.client.responses[-1].released)

    async def test_metadata_mismatch_is_rejected_without_a_database_checksum(self):
        key = uuid4().hex
        self.client.objects[f"documents/{key}"] = (b"corrupt", "0" * 64)
        with self.assertRaises(DocumentIntegrityError):
            await self.store.read(key)

    async def test_reads_are_bounded_even_when_content_length_lies(self):
        response = FakeResponse(b"x" * (MAX_DOCUMENT_BYTES + 1), advertised_size=1)
        self.client.get_object = Mock(return_value=response)
        with self.assertRaises(DocumentIntegrityError):
            await self.store.read(uuid4().hex)
        self.assertTrue(all(0 < size <= MAX_DOCUMENT_BYTES + 1 for size in response.read_sizes))
        self.assertTrue(response.closed)
        self.assertTrue(response.released)

    async def test_read_failure_still_releases_response_and_hides_provider_details(self):
        response = FakeResponse(b"source")
        response.read = Mock(side_effect=OSError("secret-value provider error"))
        self.client.get_object = Mock(return_value=response)
        with self.assertRaises(DocumentStorageError) as raised:
            await self.store.read(uuid4().hex)
        self.assertNotIn("secret-value", str(raised.exception))
        self.assertTrue(response.closed)
        self.assertTrue(response.released)

    async def test_non_s3_provider_errors_are_sanitized(self):
        self.client.list_objects.side_effect = MinioException("secret-value from invalid provider response")
        with self.assertRaises(DocumentStorageError) as raised:
            await self.store.initialize()
        self.assertNotIn("secret-value", str(raised.exception))

    async def test_incomplete_response_is_rejected_without_remote_metadata(self):
        response = FakeResponse(b"partial", advertised_size=100)
        self.client.get_object = Mock(return_value=response)
        with self.assertRaises(DocumentIntegrityError):
            await self.store.read(uuid4().hex)
        self.assertTrue(response.closed)
        self.assertTrue(response.released)

    async def test_missing_object_and_unavailable_bucket_have_safe_errors(self):
        with self.assertRaises(DocumentNotFoundError):
            await self.store.read(uuid4().hex)
        self.client.list_objects.side_effect = s3_error("NoSuchBucket")
        with self.assertRaises(DocumentStorageError):
            await self.store.initialize()
        self.client.list_objects.side_effect = s3_error("AccessDenied")
        with self.assertRaises(DocumentStorageError) as raised:
            await self.store.initialize()
        self.assertNotIn("secret-value", raised.exception.public_message)

    async def test_invalid_uploads_are_rejected_before_network_io(self):
        for content in (b"", b"x" * (MAX_DOCUMENT_BYTES + 1), "text"):
            with self.subTest(content_type=type(content)), self.assertRaises(ValueError):
                await self.store.put(content, "source.txt")
        for key in ("../escape", "A" * 32, "", "/" + uuid4().hex):
            with self.subTest(key=key), self.assertRaises(ValueError):
                await self.store.read(key)
            with self.subTest(delete_key=key), self.assertRaises(ValueError):
                await self.store.delete(key)
        self.assertEqual([], self.client.thread_ids)

    async def test_explicit_migration_key_is_idempotent_and_never_overwrites(self):
        key = uuid4().hex
        original = await self.store.put(b"original", "source.txt", storage_key=key)
        repeated = await self.store.put(b"original", "source.txt", storage_key=key)
        self.assertEqual(original, repeated)
        with self.assertRaises(DocumentConflictError):
            await self.store.put(b"different", "source.txt", storage_key=key)
        self.assertEqual(b"original", await self.store.read(key))

    async def test_concurrent_migration_of_different_documents_has_one_winner(self):
        key = uuid4().hex
        results = await asyncio.gather(
            self.store.put(b"first", "a.txt", storage_key=key),
            self.store.put(b"second", "b.txt", storage_key=key),
            return_exceptions=True,
        )
        self.assertEqual(1, sum(isinstance(result, DocumentConflictError) for result in results))
        self.assertIn(await self.store.read(key), (b"first", b"second"))

    async def test_concurrent_migration_of_same_document_is_idempotent(self):
        key = uuid4().hex
        first, second = await asyncio.gather(
            self.store.put(b"same", "source.txt", storage_key=key),
            self.store.put(b"same", "source.txt", storage_key=key),
        )
        self.assertEqual(first, second)

    async def test_close_is_idempotent_and_prevents_later_operations(self):
        await self.store.aclose()
        await self.store.aclose()
        self.pool.clear.assert_called_once()
        with self.assertRaises(DocumentStorageError):
            await self.store.put(b"new", "source.txt")
        with self.assertRaises(DocumentStorageError):
            await self.store.delete(uuid4().hex)


class ConditionalUploadContractTests(unittest.TestCase):
    def test_pinned_sdk_signs_create_only_header_for_one_part_including_maximum_size(self):
        client = _CreateOnlyMinio("minio:9000", access_key="user", secret_key="secret", secure=False)
        response = SimpleNamespace(headers={"etag": "example"})
        with patch.object(client, "_execute", return_value=response) as execute:
            content = b"x" * MAX_DOCUMENT_BYTES
            client.put_object("dossiers", "documents/key", BytesIO(content), len(content), part_size=MAX_DOCUMENT_BYTES)
        execute.assert_called_once()
        self.assertEqual("PUT", execute.call_args.args[0])
        self.assertEqual("*", execute.call_args.kwargs["headers"]["If-None-Match"])
        self.assertEqual(content, execute.call_args.kwargs["body"])


@unittest.skipUnless(os.getenv("SW_TEST_MINIO_ENDPOINT"), "An isolated MinIO test server is not configured")
class RealMinioDocumentTests(unittest.IsolatedAsyncioTestCase):
    async def test_persistent_round_trip_and_atomic_no_overwrite(self):
        options = dict(
            endpoint=os.environ["SW_TEST_MINIO_ENDPOINT"],
            access_key=os.environ["SW_TEST_MINIO_ACCESS_KEY"],
            secret_key=os.environ["SW_TEST_MINIO_SECRET_KEY"],
            bucket=os.environ["SW_TEST_MINIO_BUCKET"],
            secure=os.getenv("SW_TEST_MINIO_SECURE", "false").lower() == "true",
            prefix=os.getenv("SW_TEST_MINIO_PREFIX", "documents"),
        )
        key = uuid4().hex
        store = MinioDocumentStore(**options)
        try:
            await store.initialize()
            document = await store.put("Досье".encode(), "досье.txt")
        finally:
            await store.aclose()
        restored = MinioDocumentStore(**options)
        try:
            self.assertEqual(
                "Досье".encode(), await restored.read(document.storage_key, expected_sha256=document.sha256)
            )
            results = await asyncio.gather(
                restored.put(b"first", "a.txt", storage_key=key),
                restored.put(b"second", "b.txt", storage_key=key),
                return_exceptions=True,
            )
            self.assertEqual(1, sum(isinstance(result, DocumentConflictError) for result in results), results)
            with self.assertRaises(DocumentNotFoundError):
                await restored.read(uuid4().hex)
            await restored.delete(document.storage_key)
            await restored.delete(document.storage_key)
            await restored.delete(uuid4().hex)
            with self.assertRaises(DocumentNotFoundError):
                await restored.read(document.storage_key)
        finally:
            try:
                await restored.delete(key)
                await restored.delete(document.storage_key)
            finally:
                await restored.aclose()
