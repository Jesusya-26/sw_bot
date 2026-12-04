"""Authorize private card images before handing them to the common renderer."""

from contextlib import asynccontextmanager

from sw_bot.application.ports.documents import DocumentStorageError
from sw_bot.interfaces.telegram.controls import send
from sw_bot.interfaces.telegram.media import prepare_photo
from sw_bot.interfaces.telegram.screens import media_screen
from sw_bot.interfaces.telegram.screens import return_callback as screen_return_callback
from sw_bot.shared.errors.common import EntityNotFoundById


async def _preview(services, telegram_id, attachment_id):
    """Reload attachment access before obtaining bytes for a gallery preview."""
    try:
        downloaded = await services.attachments.download(telegram_id=telegram_id, attachment_id=attachment_id)
        return await prepare_photo(downloaded)
    except (DocumentStorageError, EntityNotFoundById):
        return None


async def _entity_photos(services, telegram_id, kind, target_id):
    """Load the main character portrait or every permitted building image."""
    if kind == "character":
        try:
            downloaded = await services.attachments.get_main(telegram_id=telegram_id, character_id=target_id)
        except (DocumentStorageError, EntityNotFoundById):
            return ()
        photo = await prepare_photo(downloaded) if downloaded is not None else None
        return (photo,) if photo is not None else ()
    page = await services.attachments.list_for_target(
        telegram_id=telegram_id,
        target_kind=kind,
        target_id=target_id,
        kind="image",
        limit=1 if kind == "mission" else 3,
    )
    photos = []
    for attachment in page.items:
        photo = await _preview(services, telegram_id, attachment.attachment_id)
        if photo is not None:
            photos.append(photo)
    return tuple(photos)


@asynccontextmanager
async def entity_card(services, telegram_id, kind, target_id, *, view_callback=None, return_callback=None):
    """Keep fresh authorized images attached throughout a related screen render."""
    photos = await _entity_photos(services, telegram_id, kind, target_id)
    with media_screen(kind, target_id, photos, view_action=view_callback, return_action=return_callback):
        yield


async def preview_card(message, services, telegram_id, attachment, text, rows):
    """Show one selected image and its controls without creating a separate photo."""
    photo = await _preview(services, telegram_id, attachment.attachment_id)
    with media_screen(
        attachment.target_kind,
        attachment.target_id,
        (photo,) if photo is not None else (),
        return_action=screen_return_callback(message),
    ):
        await send(message, text, rows)
