"""Private generated dossier files, separate from immutable uploaded sources."""

# Public file format names mirror the export API.
# pylint: disable=redefined-builtin,too-few-public-methods

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from sw_bot.modules.characters.queries import DossierView

EXPORT_FORMATS = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "txt": "text/plain; charset=utf-8",
}


@dataclass(frozen=True)
class ExportedDossier:
    """A complete, authorized file ready for a transport to deliver."""

    content: bytes
    filename: str
    mime: str


@dataclass(frozen=True)
class CachedExport:
    """Bind cached bytes to their semantic dossier and their own integrity digest."""

    content: bytes
    signature: str
    sha256: str


class ExportCache(Protocol):
    """Cache at most one file per character and format outside the source namespace."""

    async def initialize(self) -> None:
        """Verify access to pre-provisioned generated-file storage."""

    async def aclose(self) -> None:
        """Release resources owned by the cache adapter."""

    async def read(self, character_id: int, format: str) -> CachedExport | None:
        """Return a bounded entry, or None when it is missing or malformed."""

    async def write(self, character_id: int, format: str, entry: CachedExport) -> None:
        """Replace a generated file without changing uploaded source documents."""

    async def delete(self, character_id: int, format: str) -> None:
        """Remove only the selected generated export; repeated deletion is harmless."""


class DossierRenderer(Protocol):
    """Generate a familiar dossier from accepted application data."""

    version: str

    def render(self, dossier: "DossierView", format: str) -> bytes:
        """Render a complete supported file without performing network I/O."""
