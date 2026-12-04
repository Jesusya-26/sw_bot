"""MinIO document storage with bounded I/O and atomic create-only uploads."""

import asyncio
import hashlib
import re
from collections.abc import Callable
from io import BytesIO
from typing import ParamSpec, TypeVar
from uuid import uuid4

import urllib3
from minio import Minio
from minio.error import MinioException, S3Error
from minio.helpers import DictType, ObjectWriteResult

from sw_bot.application.ports.documents import (
    MAX_DOCUMENT_BYTES,
    DocumentConflictError,
    DocumentIntegrityError,
    DocumentNotFoundError,
    DocumentStorageError,
    StoredDocument,
    validate_document,
    validate_storage_key,
)

_P = ParamSpec("_P")
_T = TypeVar("_T")


class _CreateOnlyMinio(Minio):
    """Supply the conditional PUT header missing from minio-py 7.2.20's public API."""

    def _put_object(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        bucket_name: str,
        object_name: str,
        data: bytes,
        headers: DictType | None = None,
        query_params: DictType | None = None,
    ) -> ObjectWriteResult:
        # Keep this SDK hook isolated and pinned: checking existence before PUT races.
        """Send the conditional header that prevents overwriting an existing immutable source object."""
        return super()._put_object(
            bucket_name, object_name, data, headers={**(headers or {}), "If-None-Match": "*"}, query_params=query_params
        )


class MinioDocumentStore:
    """Own one thread-safe SDK client; all blocking work runs outside the event loop."""

    def __init__(  # pylint: disable=too-many-arguments,too-many-locals
        self,
        *,
        endpoint: str,
        access_key: str,
        secret_key: str,
        bucket: str,
        secure: bool = True,
        region: str = "us-east-1",
        prefix: str = "documents",
        connect_timeout: float = 5.0,
        read_timeout: float = 30.0,
    ):
        """Validate the object prefix and configure one reusable client with bounded network timeouts."""
        if not prefix or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9/_-]*", prefix) or ".." in prefix.split("/"):
            raise ValueError("Invalid document object prefix")
        if not access_key or not secret_key or not bucket:
            raise ValueError("Document storage credentials and bucket must be configured")
        self._bucket = bucket
        self._prefix = prefix.rstrip("/")
        self._closed = False
        self._pool = urllib3.PoolManager(
            timeout=urllib3.Timeout(connect=connect_timeout, read=read_timeout),
            retries=urllib3.Retry(total=2, backoff_factor=0.2, status_forcelist=(500, 502, 503, 504)),
            cert_reqs="CERT_REQUIRED",
        )
        self._client = _CreateOnlyMinio(
            endpoint, access_key=access_key, secret_key=secret_key, secure=secure, region=region, http_client=self._pool
        )

    async def initialize(self) -> None:
        """Verify prefix-scoped access; provisioning belongs to deployment tooling."""
        await self._run(self._check_bucket)

    async def put(
        self, content: bytes, filename: str, *, storage_key: str | None = None, max_bytes: int = MAX_DOCUMENT_BYTES
    ) -> StoredDocument:
        """Upload once, retaining the previous bytes when a migration key is retried."""
        name, digest = validate_document(content, filename, max_bytes=max_bytes)
        key = validate_storage_key(storage_key) if storage_key is not None else uuid4().hex
        await self._run(self._put, key, content, digest)
        return StoredDocument(key, digest, len(content), name)

    async def read(
        self, storage_key: str, *, expected_sha256: str | None = None, max_bytes: int = MAX_DOCUMENT_BYTES
    ) -> bytes:
        """Retrieve a source and verify size, remote metadata and the database digest."""
        key = validate_storage_key(storage_key)
        if expected_sha256 is not None and not re.fullmatch(r"[a-f0-9]{64}", expected_sha256):
            raise ValueError("Invalid document SHA-256 checksum")
        return await self._run(self._read, key, expected_sha256, max_bytes)

    async def delete(self, storage_key: str) -> None:
        """Delete a source outside the event loop; retrying a missing key is safe."""
        key = validate_storage_key(storage_key)
        await self._run(self._delete, key)

    async def aclose(self) -> None:
        """Release this adapter's pool; repeated closure is harmless."""
        if not self._closed:
            self._closed = True
            await asyncio.to_thread(self._pool.clear)

    async def _run(self, operation: Callable[_P, _T], *args: _P.args, **kwargs: _P.kwargs) -> _T:
        """Run a blocking SDK call in a worker thread and translate storage failures at the port boundary."""
        if self._closed:
            raise DocumentStorageError()
        try:
            return await asyncio.to_thread(operation, *args, **kwargs)
        except (MinioException, urllib3.exceptions.HTTPError, OSError):
            # SDK errors can contain signed URLs or server details; never cross the port.
            raise DocumentStorageError() from None

    def _put(self, key: str, content: bytes, digest: str) -> None:
        """Create a source atomically and accept an existing key only if it stores the same bytes."""
        try:
            self._client.put_object(
                self._bucket,
                self._object_name(key),
                BytesIO(content),
                len(content),
                metadata={"sha256": digest},
                # A single PUT makes If-None-Match atomic, including files over 5 MiB.
                part_size=max(MAX_DOCUMENT_BYTES, len(content)),
            )
        except S3Error as error:
            if error.code not in {"PreconditionFailed", "ConditionalRequestConflict"}:
                raise
            try:
                existing = self._read(key, digest, len(content))
            except DocumentIntegrityError:
                raise DocumentConflictError() from None
            if existing != content:
                raise DocumentConflictError() from None

    def _read(self, key: str, expected_sha256: str | None, max_bytes: int) -> bytes:
        """Stream a bounded source and validate its length and SHA-256 before releasing the HTTP response."""
        try:
            response = self._client.get_object(self._bucket, self._object_name(key))
        except S3Error as error:
            if error.code in {"NoSuchKey", "NoSuchObject"}:
                raise DocumentNotFoundError() from None
            raise
        try:
            size = response.headers.get("content-length")
            try:
                if size is not None and not 0 < int(size) <= max_bytes:
                    raise DocumentIntegrityError()
            except ValueError:
                raise DocumentIntegrityError() from None
            content = BytesIO()
            while chunk := response.read(min(64 * 1024, max_bytes - content.tell() + 1)):
                content.write(chunk)
                if content.tell() > max_bytes:
                    raise DocumentIntegrityError()
            data = content.getvalue()
            digest = hashlib.sha256(data).hexdigest()
            metadata = response.headers.get("x-amz-meta-sha256")
            if not data or (size is not None and int(size) != len(data)):
                raise DocumentIntegrityError()
            if any(checksum is not None and checksum != digest for checksum in (metadata, expected_sha256)):
                raise DocumentIntegrityError()
            return data
        finally:
            try:
                response.close()
            finally:
                response.release_conn()

    def _object_name(self, key: str) -> str:
        """Place an already validated source key under the document prefix."""
        return f"{self._prefix}/{key}"

    def _delete(self, key: str) -> None:
        """Delete a source key idempotently, allowing an already removed object."""
        try:
            self._client.remove_object(self._bucket, self._object_name(key))
        except S3Error as error:
            if error.code not in {"NoSuchKey", "NoSuchObject"}:
                raise

    def _check_bucket(self) -> None:
        # HEAD requires unrestricted ListBucket; this also works with prefix-scoped IAM.
        """Verify that the application can list the configured document prefix."""
        next(self._client.list_objects(self._bucket, prefix=f"{self._prefix}/", recursive=True), None)
