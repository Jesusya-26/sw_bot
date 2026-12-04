"""A deletable MinIO cache isolated from immutable dossier sources."""

import asyncio
import hashlib
import re
from io import BytesIO

import urllib3
from minio import Minio
from minio.error import MinioException, S3Error

from sw_bot.application.ports.documents import MAX_DOCUMENT_BYTES, DocumentStorageError
from sw_bot.application.ports.exports import EXPORT_FORMATS, CachedExport
from sw_bot.messages import text as copy_text

# pylint: disable=redefined-builtin


class MinioExportCache:
    """Store one bounded object for each character/format in the exports prefix."""

    def __init__(self, *, client: Minio, bucket: str, http_pool: urllib3.PoolManager | None = None):
        """Bind the cache to its bucket, client and optional owned HTTP pool."""
        self._client = client
        self._bucket = bucket
        self._pool = http_pool

    async def initialize(self) -> None:
        """Verify prefix access without provisioning or changing bucket permissions."""
        await self._run(lambda: next(self._client.list_objects(self._bucket, prefix="exports/", recursive=True), None))

    async def aclose(self) -> None:
        """Close only the pool owned by this cache instance."""
        if self._pool is not None:
            await asyncio.to_thread(self._pool.clear)

    async def read(self, character_id: int, format: str) -> CachedExport | None:
        """Discard malformed cache objects; source objects cannot be addressed here."""
        return await self._run(self._read, self._key(character_id, format))

    async def write(self, character_id: int, format: str, entry: CachedExport) -> None:
        """Atomically replace one complete object with its integrity metadata."""
        key = self._key(character_id, format)
        if (
            not 0 < len(entry.content) <= MAX_DOCUMENT_BYTES
            or not re.fullmatch(r"[a-f0-9]{64}", entry.signature)
            or hashlib.sha256(entry.content).hexdigest() != entry.sha256
        ):
            raise ValueError("Invalid generated export")
        await self._run(
            self._client.put_object,
            self._bucket,
            key,
            BytesIO(entry.content),
            len(entry.content),
            content_type=EXPORT_FORMATS[format],
            metadata={"signature": entry.signature, "sha256": entry.sha256},
        )

    async def delete(self, character_id: int, format: str) -> None:
        """Delete a generated cache entry; originals have a different inaccessible prefix."""
        await self._run(self._client.remove_object, self._bucket, self._key(character_id, format))

    async def _run(self, operation, *args, **kwargs):
        """Run one synchronous storage operation off the event loop and hide provider exceptions."""
        try:
            return await asyncio.to_thread(operation, *args, **kwargs)
        except (MinioException, urllib3.exceptions.HTTPError, OSError):
            raise DocumentStorageError(copy_text("files.export_cache.MinioExportCache._run.text_01")) from None

    @staticmethod
    def _key(character_id, format):
        """Build a cache key only for a supported export format and valid character identifier."""
        if isinstance(character_id, bool) or not isinstance(character_id, int) or not 0 < character_id < 2**63:
            raise ValueError("Invalid character identifier")
        if format not in EXPORT_FORMATS:
            raise ValueError("Invalid export format")
        return f"exports/{character_id}/{format}"

    def _read(self, key):
        """Read and verify a bounded cached export, releasing the HTTP connection in all cases."""
        try:
            response = self._client.get_object(self._bucket, key)
        except S3Error as error:
            if error.code in {"NoSuchKey", "NoSuchObject"}:
                return None
            raise
        entry = None
        try:
            signature = response.headers.get("x-amz-meta-signature", "")
            checksum = response.headers.get("x-amz-meta-sha256", "")
            try:
                size = int(response.headers.get("content-length", "0"))
            except (TypeError, ValueError):
                size = 0
            if 0 < size <= MAX_DOCUMENT_BYTES and re.fullmatch(r"[a-f0-9]{64}", signature):
                content = response.read(MAX_DOCUMENT_BYTES + 1)
                if len(content) == size and hashlib.sha256(content).hexdigest() == checksum:
                    entry = CachedExport(content, signature, checksum)
        finally:
            try:
                response.close()
            finally:
                response.release_conn()
        if entry is None:
            self._client.remove_object(self._bucket, key)
        return entry
