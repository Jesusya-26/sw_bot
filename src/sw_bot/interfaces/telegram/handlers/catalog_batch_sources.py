"""Inspect original batch evidence and read lossless JSON row corrections."""

import json
from decimal import Decimal
from pathlib import PurePosixPath

from aiogram.types import BufferedInputFile

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.messages import text as copy_text

from .catalog_admin_ui import screen
from .source_uploads import MAX_UPLOAD_BYTES, BoundedUploadBuffer


def _object(pairs):
    """Decode an object while rejecting duplicate JSON keys."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise ApplicationValidationError(copy_text("catalog_batch_sources._object.text_01", key=key))
        result[key] = value
    return result


def _constant(_value):
    """Reject non-finite JSON numbers in a catalog source row."""
    raise ApplicationValidationError(copy_text("catalog_batch_sources._constant.text_01"))


def _native(value, depth=0):
    """Recursively convert JSON values into the form's supported scalar types."""
    if depth > 128:
        raise ApplicationValidationError(copy_text("catalog_batch_sources._native.text_01"))
    if isinstance(value, Decimal):
        if value == value.to_integral_value():
            if value.adjusted() > 4000:
                raise ApplicationValidationError(copy_text("catalog_batch_sources._native.text_02"))
            return int(value)
        number = float(value)
        if Decimal(str(number)) != value:
            raise ApplicationValidationError(copy_text("catalog_batch_sources._native.text_03"))
        return number
    if isinstance(value, dict):
        return {key: _native(item, depth + 1) for key, item in value.items()}
    if isinstance(value, list):
        return [_native(item, depth + 1) for item in value]
    return value


def json_row(text):
    """Parse one strict JSON source record for catalog review."""
    try:
        value = json.loads(text, object_pairs_hook=_object, parse_float=Decimal, parse_constant=_constant)
        if not isinstance(value, dict):
            raise ApplicationValidationError(copy_text("catalog_batch_sources.json_row.text_01"))
        value = _native(value)
        json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
        return value
    except (ValueError, OverflowError, RecursionError) as exc:
        if isinstance(exc, ApplicationValidationError):
            raise
        raise ApplicationValidationError(copy_text("catalog_batch_sources.json_row.text_02")) from exc


async def raw_row_prompt(message, services, telegram_id, state, entry):
    # The adapter keeps message, trusted actor, and persisted dialogue separate.
    # pylint: disable=too-many-arguments,too-many-positional-arguments
    """Build the editor prompt for one raw source record."""
    source = entry.get("corrected_source_record", entry.get("source_record", {}))
    raw = json.dumps(source, ensure_ascii=False, indent=2)
    body = copy_text("catalog_batch_sources.raw_row_prompt.text_01")
    body += copy_text("catalog_batch_sources.raw_row_prompt.text_02")
    body += raw if len(raw) <= 3000 else raw[:3000] + copy_text("catalog_batch_sources.raw_row_prompt.text_03")
    await screen(
        message,
        services,
        telegram_id,
        {**state.payload, "raw_row_index": entry["index"]},
        copy_text("catalog_batch_sources.raw_row_prompt.text_04"),
        body,
        [
            (
                copy_text("catalog_batch_sources.raw_row_prompt.text_05"),
                {"action": "batch_entry", "index": entry["index"]},
            )
        ],
        state,
        step="catalog_admin_batch_raw",
    )


async def read_raw_row(message, text=None):
    """Read a single catalog source row from text or a supported file."""
    document = getattr(message, "document", None)
    if document is not None:
        filename = document.file_name or ""
        if PurePosixPath(filename.replace("\\", "/")).suffix.casefold() != ".json":
            raise ApplicationValidationError(copy_text("catalog_batch_sources.read_raw_row.text_01"))
        if document.file_size is not None and document.file_size > MAX_UPLOAD_BYTES:
            raise ApplicationValidationError(copy_text("catalog_batch_sources.read_raw_row.text_02"))
        buffer = BoundedUploadBuffer()
        await message.bot.download(document, destination=buffer)
        try:
            text = buffer.getvalue().decode("utf-8-sig")
        except UnicodeError as exc:
            raise ApplicationValidationError(copy_text("catalog_batch_sources.read_raw_row.text_03")) from exc
    text = message.text if text is None else text
    try:
        source_size = len(text.encode("utf-8")) if text else 0
    except UnicodeError as exc:
        raise ApplicationValidationError(copy_text("catalog_batch_sources.read_raw_row.text_04")) from exc
    if not source_size or source_size > 2_000_000:
        raise ApplicationValidationError(copy_text("catalog_batch_sources.read_raw_row.text_05"))
    return json_row(text)


async def download_source(message, services, telegram_id, batch_id):
    """Download a catalog file after checking its Telegram metadata and size."""
    source = await services.catalog_admin.get_batch_source(telegram_id=telegram_id, batch_id=batch_id)
    original = PurePosixPath(source["source_name"].replace("\\", "/")).name
    extension = PurePosixPath(original).suffix.casefold()
    filename = (
        original
        if extension in {".json", ".csv", ".txt"}
        else (PurePosixPath(original).stem or "catalog-source") + ".txt"
    )
    await message.answer_document(
        BufferedInputFile(source["source_text"].encode("utf-8"), filename=filename),
        caption=copy_text("catalog_batch_sources.download_source.text_01"),
        parse_mode=None,
    )
