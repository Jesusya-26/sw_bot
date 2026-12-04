"""Validate bounded originals and classify verified raster bytes for galleries."""

import warnings
from io import BytesIO
from struct import error as StructError

from PIL import Image, UnidentifiedImageError

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.application.ports.documents import validate_document
from sw_bot.messages import text as copy_text

IMAGE_MEDIA_TYPES = {"JPEG": "image/jpeg", "PNG": "image/png", "GIF": "image/gif", "WEBP": "image/webp"}
MAX_IMAGE_PIXELS = 20_000_000
MAX_TARGET_FILES = 100
MAX_CHARACTER_IMAGES = 20
MAX_BUILDING_IMAGES = 3


def classify_image(content: bytes) -> str:
    """Return an allowlisted image type only after decoding and integrity verification."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(content), formats=tuple(IMAGE_MEDIA_TYPES)) as image:
                media_type = IMAGE_MEDIA_TYPES.get(image.format)
                if media_type is None or image.width * image.height > MAX_IMAGE_PIXELS:
                    return "application/octet-stream"
                image.verify()
            # verify() checks structure; load() also rejects truncated pixel data.
            with Image.open(BytesIO(content), formats=tuple(IMAGE_MEDIA_TYPES)) as image:
                image.load()
            return media_type
    except (
        UnidentifiedImageError,
        OSError,
        SyntaxError,
        ValueError,
        EOFError,
        OverflowError,
        StructError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ):
        return "application/octet-stream"


def validate_upload(content: bytes, filename: str, submission_key: str) -> dict:
    """Normalize metadata independently from client extensions and declared MIME types."""
    try:
        file_name, digest = validate_document(content, filename)
    except ValueError:
        raise ApplicationValidationError(copy_text("attachments.validation.validate_upload.text_01")) from None
    if (
        not isinstance(submission_key, str)
        or not 1 <= len(submission_key) <= 96
        or any(ord(char) < 32 for char in submission_key)
    ):
        raise ApplicationValidationError(copy_text("attachments.validation.validate_upload.text_02"))
    media_type = classify_image(content)
    return {
        "file_name": file_name,
        "sha256": digest,
        "byte_size": len(content),
        "media_type": media_type,
        "is_image": media_type.startswith("image/"),
    }
