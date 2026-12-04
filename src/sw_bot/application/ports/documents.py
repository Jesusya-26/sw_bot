"""Durable, private dossier sources addressed by opaque immutable keys."""

import hashlib
import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Protocol

from sw_bot.shared.errors import BackendError

MAX_DOCUMENT_BYTES = 10 * 1024 * 1024
MAX_MODEL_BYTES = 80 * 1024 * 1024


@dataclass(frozen=True)
class StoredDocument:
    """Storage metadata persisted beside the owning dossier source."""

    storage_key: str
    sha256: str
    byte_size: int
    file_name: str


class DocumentStorageError(BackendError):
    """A source cannot be accessed; provider details must stay internal."""

    def __init__(self, message: str = "Хранилище документов временно недоступно. Попробуйте позже."):
        """Store a safe error message for display by Telegram and HTTP adapters."""
        super().__init__(message)
        self.public_message = message

    def __str__(self) -> str:
        """Return the public storage error message without provider details."""
        return self.public_message


class DocumentNotFoundError(DocumentStorageError):
    """The database references a missing object."""

    def __init__(self):
        """Use the standard message for a missing original document."""
        super().__init__("Исходный документ не найден в хранилище.")


class DocumentIntegrityError(DocumentStorageError):
    """Stored bytes do not satisfy the document size or checksum contract."""

    def __init__(self):
        """Use the standard message for size or checksum mismatches."""
        super().__init__("Исходный документ повреждён. Обратитесь к администратору.")


class DocumentConflictError(DocumentStorageError):
    """A requested migration key already belongs to different bytes."""

    def __init__(self):
        """Use the standard message for immutable storage key conflicts."""
        super().__init__("Ключ документа уже занят другим содержимым.")


def validate_storage_key(key: str) -> str:
    """Accept only the UUID hexadecimal keys used by existing source rows."""
    if not isinstance(key, str) or not re.fullmatch(r"[a-f0-9]{32}", key):
        raise ValueError("Invalid document storage key")
    return key


def normalize_filename(filename: str) -> str:
    """Strip client-side directories while retaining a valid display name."""
    if not isinstance(filename, str):
        raise ValueError("Invalid document filename")
    name = PurePosixPath(filename.replace("\\", "/")).name
    if not name or name in {".", ".."} or len(name) > 255 or any(ord(char) < 32 for char in name):
        raise ValueError("Invalid document filename")
    return name


def validate_document(content: bytes, filename: str, *, max_bytes: int = MAX_DOCUMENT_BYTES) -> tuple[str, str]:
    """Validate an upload and return its normalized name and SHA-256 digest."""
    if not isinstance(content, bytes) or not content or len(content) > max_bytes:
        raise ValueError(f"Document size must be between 1 and {max_bytes} bytes")
    return normalize_filename(filename), hashlib.sha256(content).hexdigest()


class DocumentStore(Protocol):
    """Store private immutable sources without exposing provider I/O to callers."""

    async def put(
        self, content: bytes, filename: str, *, storage_key: str | None = None, max_bytes: int = MAX_DOCUMENT_BYTES
    ) -> StoredDocument:
        """Create an object; a supplied migration key is idempotent for identical bytes."""

    async def read(
        self, storage_key: str, *, expected_sha256: str | None = None, max_bytes: int = MAX_DOCUMENT_BYTES
    ) -> bytes:
        """Read bounded bytes and verify their database checksum when supplied."""

    async def delete(self, storage_key: str) -> None:
        """Remove an object; a missing key already satisfies the deletion request."""

    async def initialize(self) -> None:
        """Check access to the pre-provisioned storage without granting permissions."""

    async def aclose(self) -> None:
        """Release connections owned by this instance."""
