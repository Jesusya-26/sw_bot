"""Download Telegram source files with a shared size limit."""

from io import BytesIO
from pathlib import PurePosixPath

from aiogram.types import Message

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.messages import text as copy_text

MAX_UPLOAD_BYTES = 10 * 1024 * 1024


class BoundedUploadBuffer(BytesIO):
    """Enforce the upload limit even when Telegram omits or misreports file size."""

    def write(self, data: bytes) -> int:
        """Append a dossier download chunk within the configured size limit."""
        if self.tell() + len(data) > MAX_UPLOAD_BYTES:
            raise ApplicationValidationError(copy_text("catalog_batch_sources.read_raw_row.text_02"))
        return super().write(data)


async def download_dossier_source(message: Message) -> tuple[str, str, bytes]:
    """Read a Telegram dossier document with the same bounds for both import paths."""
    document = message.document
    filename = document.file_name or ""
    extension = PurePosixPath(filename.replace("\\", "/")).suffix.casefold()
    if extension not in (".txt", ".docx", ".pdf"):
        raise ApplicationValidationError(copy_text("imports._upload_source.text_02"))
    if document.file_size is not None and document.file_size > MAX_UPLOAD_BYTES:
        raise ApplicationValidationError(copy_text("catalog_batch_sources.read_raw_row.text_02"))
    buffer = BoundedUploadBuffer()
    await message.bot.download(document, destination=buffer)
    return filename, extension, buffer.getvalue()
