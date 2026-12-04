"""Build an authorized village file and recheck access after rendering."""

import asyncio
import re
from dataclasses import dataclass

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.application.ports.documents import MAX_DOCUMENT_BYTES
from sw_bot.messages import text as copy_text


@dataclass(frozen=True)
class VillageExportFile:
    """Carry the rendered bytes and download metadata for a village snapshot."""

    content: bytes
    file_name: str
    content_type: str


class VillageExportService:
    """Export current data without caching sensitive village records or attachments."""

    def __init__(self, villages, renderer):
        """Bind the authorization-aware snapshot reader and document renderer."""
        self._villages, self._renderer = villages, renderer

    async def export(self, *, telegram_id: int, village_id: int, file_format: str = "pdf") -> VillageExportFile:
        """Render a complete snapshot and deny delivery if administrative access was revoked."""
        if file_format not in {"pdf", "json"}:
            raise ApplicationValidationError(copy_text("vexport.format_error"))
        for _attempt in range(3):
            data = await self._villages.get_export_data(telegram_id=telegram_id, village_id=village_id)
            content = await asyncio.to_thread(self._renderer.render, data, file_format)
            if not content or len(content) > MAX_DOCUMENT_BYTES:
                raise ApplicationValidationError(copy_text("vexport.size_error"))
            current = await self._villages.get_export_data(telegram_id=telegram_id, village_id=village_id)
            if current != data:
                continue
            name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", data["village"]["name"]).strip(" .")[:100]
            return VillageExportFile(
                content,
                f"{name or village_id}.{file_format}",
                "application/pdf" if file_format == "pdf" else "application/json",
            )
        raise ConflictError(copy_text("vexport.changed"))
