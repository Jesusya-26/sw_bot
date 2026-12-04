"""Explicit, non-destructive transfer of legacy dossier originals to object storage."""

import hashlib
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select

from sw_bot.application.ports.documents import MAX_DOCUMENT_BYTES, DocumentStore, validate_storage_key
from sw_bot.database.manager import PostgresConnectionManager
from sw_bot.database.models import DossierSource


@dataclass(frozen=True)
class MigrationResult:
    """Summarize the source documents checked and bytes uploaded by a legacy storage migration."""

    checked: int
    uploaded: int
    byte_size: int


def read_legacy_document(source_dir: Path, source: dict) -> bytes:
    """Read one bounded original, verifying its immutable database identity before upload."""
    key = validate_storage_key(source["storage_key"])
    directory = (source_dir / "documents").resolve()
    path = directory / f"{key}.bin"
    if path.resolve().parent != directory:
        raise ValueError(f"Legacy document escapes its directory: {key}")
    with path.open("rb") as stream:
        content = stream.read(MAX_DOCUMENT_BYTES + 1)
    if not content or len(content) > MAX_DOCUMENT_BYTES:
        raise ValueError(f"Legacy document has an invalid size: {key}")
    if len(content) != source["byte_size"] or hashlib.sha256(content).hexdigest() != source["sha256"]:
        raise ValueError(f"Legacy document does not match its database checksum: {key}")
    return content


async def migrate_documents(
    manager: PostgresConnectionManager, documents: DocumentStore, source_dir: Path, *, apply: bool = False
) -> MigrationResult:
    """Copy originals with unchanged keys; preview by default and never update the database or delete files.

    Run with uploads paused. A failed transfer can be rerun: the document store
    accepts existing identical content and rejects conflicting objects atomically.
    """
    async with manager.transaction() as connection:
        sources = tuple(
            dict(row)
            for row in (
                await connection.execute(
                    select(
                        DossierSource.storage_key,
                        DossierSource.sha256,
                        DossierSource.byte_size,
                        DossierSource.file_name,
                    ).order_by(DossierSource.source_id)
                )
            ).mappings()
        )
    if apply:
        await documents.initialize()
    total_bytes = 0
    for source in sources:
        content = read_legacy_document(source_dir, source)
        if apply:
            await documents.put(content, source["file_name"], storage_key=source["storage_key"])
            await documents.read(source["storage_key"], expected_sha256=source["sha256"])
        total_bytes += len(content)
    return MigrationResult(len(sources), len(sources) if apply else 0, total_bytes)
