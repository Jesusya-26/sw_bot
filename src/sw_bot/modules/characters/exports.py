"""Authorize current dossier exports and reuse only matching private cache entries."""

import asyncio
import hashlib
import json
import re
from datetime import date, datetime
from decimal import Decimal

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.application.ports.documents import MAX_DOCUMENT_BYTES, DocumentStorageError
from sw_bot.application.ports.exports import (
    EXPORT_FORMATS,
    CachedExport,
    DossierRenderer,
    ExportCache,
    ExportedDossier,
)
from sw_bot.messages import text as copy_text
from sw_bot.modules.characters.queries import CharacterReadService, DossierView

# Public file format names mirror the export API; this service owns one use case.
# pylint: disable=redefined-builtin,too-few-public-methods


def _json_value(value):
    """Encode database values consistently for content-sensitive dossier cache keys."""
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    raise TypeError(f"Unsupported export value: {type(value).__name__}")


def dossier_signature(dossier: DossierView, renderer_version: str) -> str:
    """Include accepted catalog text and all sections, not merely profile edits."""
    encoded = json.dumps(
        {"renderer": renderer_version, "character_id": dossier.character_id, "sections": dossier.sections},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=_json_value,
        allow_nan=False,
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def exported_dossier(name: str, format: str, content: bytes) -> ExportedDossier:
    """Use the same safe file metadata for standard and designed dossiers."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name).strip(" .")[:120] or "Персонаж"
    return ExportedDossier(content, f"Досье {name}.{format}", EXPORT_FORMATS[format])


class DossierExportService:
    """Serialize local generators and verify current access before using any cached file."""

    def __init__(self, characters: CharacterReadService, cache: ExportCache | None, renderer: DossierRenderer):
        """Bind the authorized dossier reader, storage and export renderer dependencies."""
        self._characters = characters
        self._cache = cache
        self._renderer = renderer
        self._locks: dict[int, asyncio.Lock] = {}

    async def export(self, *, telegram_id: int, character_id: int, format: str = "pdf") -> ExportedDossier:
        """Return a verified cache hit or regenerate from a current accepted dossier."""
        if format not in EXPORT_FORMATS:
            raise ApplicationValidationError(copy_text("characters.exports.DossierExportService.export.text_01"))
        if self._cache is None:
            raise DocumentStorageError(copy_text("characters.exports.DossierExportService.export.text_02"))
        async with self._locks.setdefault(character_id, asyncio.Lock()):
            for _attempt in range(3):
                dossier = await self._characters.get_dossier(telegram_id=telegram_id, character_id=character_id)
                signature = dossier_signature(dossier, self._renderer.version)
                cached = await self._current_cache(character_id, format, signature)
                if cached is not None:
                    current = await self._characters.get_dossier(telegram_id=telegram_id, character_id=character_id)
                    if dossier_signature(current, self._renderer.version) != signature:
                        continue
                    return exported_dossier(current.name, format, cached.content)
                content = await asyncio.to_thread(self._renderer.render, dossier, format)
                if not content or len(content) > MAX_DOCUMENT_BYTES:
                    raise ApplicationValidationError(
                        copy_text("characters.exports.DossierExportService.export.text_03")
                    )
                current = await self._characters.get_dossier(telegram_id=telegram_id, character_id=character_id)
                if dossier_signature(current, self._renderer.version) != signature:
                    continue
                entry = CachedExport(content, signature, hashlib.sha256(content).hexdigest())
                await self._cache.write(character_id, format, entry)
                current = await self._characters.get_dossier(telegram_id=telegram_id, character_id=character_id)
                if dossier_signature(current, self._renderer.version) != signature:
                    continue
                return exported_dossier(current.name, format, content)
        raise ConflictError(copy_text("characters.exports.DossierExportService.export.text_04"))

    async def _current_cache(self, character_id: int, format: str, signature: str) -> CachedExport | None:
        """Look up an exported document matching the current content and requested format."""
        selected = None
        for candidate in EXPORT_FORMATS:
            entry = await self._cache.read(character_id, candidate)
            if entry is None:
                continue
            valid = entry.signature == signature and hashlib.sha256(entry.content).hexdigest() == entry.sha256
            if not valid:
                await self._cache.delete(character_id, candidate)
            elif candidate == format:
                selected = entry
        return selected
