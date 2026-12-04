"""In-memory implementation of the document port for application behavior tests."""

import hashlib
from uuid import uuid4

from sw_bot.application.ports.documents import (
    MAX_DOCUMENT_BYTES,
    DocumentConflictError,
    DocumentIntegrityError,
    DocumentNotFoundError,
    StoredDocument,
    validate_document,
    validate_storage_key,
)


class MemoryDocumentStore:
    def __init__(self):
        self.objects = {}

    async def initialize(self):
        pass

    async def aclose(self):
        pass

    async def put(self, content, filename, *, storage_key=None, max_bytes=MAX_DOCUMENT_BYTES):
        filename, digest = validate_document(content, filename, max_bytes=max_bytes)
        key = validate_storage_key(storage_key) if storage_key is not None else uuid4().hex
        if key in self.objects and self.objects[key] != content:
            raise DocumentConflictError()
        self.objects[key] = content
        return StoredDocument(key, digest, len(content), filename)

    async def read(self, storage_key, *, expected_sha256=None, max_bytes=MAX_DOCUMENT_BYTES):
        key = validate_storage_key(storage_key)
        if key not in self.objects:
            raise DocumentNotFoundError()
        content = self.objects[key]
        if len(content) > max_bytes:
            raise DocumentIntegrityError()
        if expected_sha256 is not None and hashlib.sha256(content).hexdigest() != expected_sha256:
            raise DocumentIntegrityError()
        return content

    async def delete(self, storage_key):
        key = validate_storage_key(storage_key)
        self.objects.pop(key, None)
