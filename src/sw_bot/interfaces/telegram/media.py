"""Send private attachment bytes as bounded previews or unchanged file downloads."""

from __future__ import annotations

from asyncio import to_thread
from collections.abc import Sequence
from io import BytesIO
from math import ceil
from typing import TYPE_CHECKING

from aiogram.types import BufferedInputFile, InputMediaPhoto, Message
from PIL import Image, ImageOps, UnidentifiedImageError

from sw_bot.messages import text as copy_text

if TYPE_CHECKING:
    from sw_bot.modules.attachments.contracts import AttachmentDownload


def _preview(download: AttachmentDownload) -> BufferedInputFile | None:
    """Resolve preview media from the data available to the current viewer."""
    if not download.attachment.is_image:
        return None
    try:
        with Image.open(BytesIO(download.content)) as original:
            if original.format not in {"JPEG", "PNG", "GIF", "WEBP"} or original.width * original.height > 20_000_000:
                return None
            image = ImageOps.exif_transpose(original)
            image.thumbnail((2560, 2560))
            image = image.convert("RGBA")
            # Telegram accepts photos with a width/height ratio no greater than 20.
            size = (max(image.width, ceil(image.height / 20)), max(image.height, ceil(image.width / 20)))
            background = Image.new("RGB", size, "white")
            offset = ((size[0] - image.width) // 2, (size[1] - image.height) // 2)
            background.paste(image, offset, image.getchannel("A"))
            output = BytesIO()
            background.save(output, format="JPEG", quality=85)
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return None
    return BufferedInputFile(output.getvalue(), filename=f"attachment-{download.attachment.attachment_id}.jpg")


async def prepare_photo(download: AttachmentDownload) -> BufferedInputFile | None:
    """Normalize private image bytes off the event loop for Telegram photo delivery."""
    return await to_thread(_preview, download)


async def show_images(message: Message, downloads: Sequence[AttachmentDownload]) -> bool:
    """Send up to three previews; let callers retain a separate editable text card."""
    images = []
    for download in downloads:
        preview = await prepare_photo(download)
        if preview is not None:
            images.append(preview)
        if len(images) == 3:
            break
    if not images:
        return False
    if len(images) == 1:
        await message.answer_photo(photo=images[0])
    else:
        await message.answer_media_group(media=[InputMediaPhoto(media=image) for image in images])
    return True


async def send_attachment(message: Message, download: AttachmentDownload) -> None:
    """Deliver the authorized original without transcoding or public storage URLs."""
    await message.answer_document(
        document=BufferedInputFile(download.content, filename=download.attachment.file_name),
        caption=copy_text("attachments.original_file"),
        parse_mode=None,
    )
