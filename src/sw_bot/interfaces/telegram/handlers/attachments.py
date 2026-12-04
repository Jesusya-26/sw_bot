"""Scoped gallery navigation and durable, bounded Telegram file collection."""

from hashlib import sha256
from io import BytesIO

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.application.ports.documents import MAX_DOCUMENT_BYTES, DocumentStorageError
from sw_bot.interfaces.telegram.controls import number, send, version_number
from sw_bot.interfaces.telegram.dossier_view import DOSSIER_CATEGORIES
from sw_bot.interfaces.telegram.media import send_attachment
from sw_bot.interfaces.telegram.screens import return_callback, view_callback
from sw_bot.interfaces.telegram.style import card
from sw_bot.interfaces.telegram.text import new_messages
from sw_bot.messages import text as copy_text
from sw_bot.shared.errors.common import AccessDeniedError

from .card_media import entity_card, preview_card
from .form_common import choose_state, finish_review_input, state_set, token

ATTACHMENT_ACTIONS = frozenset(
    {"gallery", "files", "file", "fileadd", "fileget", "filemain", "filedelete", "filepending"}
)
TARGET_KINDS = {"c": "character", "b": "building", "m": "mission"}
KINDS = {
    "all": copy_text("attachments.text_01"),
    "image": copy_text("attachments.text_02"),
    "file": copy_text("attachments.text_03"),
}


def _target(code, identifier):
    """Resolve the attachment target represented by a callback code."""
    if code not in TARGET_KINDS:
        raise ValueError("invalid attachment target")
    return TARGET_KINDS[code], number(identifier)


def _code(kind):
    """Encode the attachment target for use in a compact callback."""
    return {value: code for code, value in TARGET_KINDS.items()}[kind]


def _gallery_callback(kind, target_id):
    """Build the callback used to reopen a target's gallery."""
    if kind == "building":
        return f"sw:gallery:b:{target_id}"
    return f"sw:files:{_code(kind)}:{target_id}:all:0"


def _safe_origin(kind, target_id, callback, *, village_id=None):
    """Accept only a return route for this attachment's authorized parent."""
    if not isinstance(callback, str):
        return None
    parts = callback.split(":")
    try:
        if kind == "building" and len(parts) == 6 and parts[:2] == ["sw", "vbdetail"]:
            if number(parts[3]) != target_id or parts[4] not in {"description", "staff", "map"}:
                return None
            if village_id is not None and number(parts[2]) != village_id:
                return None
            number(parts[2])
            version_number(parts[5])
            return callback
        if kind == "mission" and parts == ["sw", "mission", str(target_id)]:
            return callback
        if kind == "character":
            if len(parts) == 3 and parts[:2] == ["sw", "char"] and number(parts[2]) == target_id:
                return callback
            if (
                len(parts) == 5
                and parts[:2] == ["sw", "sec"]
                and number(parts[2]) == target_id
                and parts[3] in DOSSIER_CATEGORIES
            ):
                version_number(parts[4])
                return callback
        elif kind == "building" and len(parts) in (5, 6):
            if parts[0] != "sw" or parts[3] != "buildings" or number(parts[4]) != target_id:
                return None
            if village_id is not None and number(parts[2]) != village_id:
                return None
            number(parts[2])
            if len(parts) == 5 and parts[1] == "vmedit":
                return callback
            if len(parts) == 6 and parts[1] == "ventry":
                version_number(parts[5])
                return callback
    except ValueError:
        return None
    return None


def _origin(message, kind, target_id, *, village_id=None, return_to=None):
    """Read and validate the screen to return to from an attachment flow."""
    return _safe_origin(
        kind, target_id, return_to or return_callback(message) or view_callback(message), village_id=village_id
    )


def _back(kind, target_id, *, village_id=None, can_manage=False, return_to=None):
    """Build the keyboard button leading back from the current file or gallery screen."""
    if kind == "character":
        return copy_text("application._route_callback.text_08"), return_to or f"sw:char:{target_id}"
    if kind == "mission":
        return copy_text("attachments._back.text_02"), return_to or f"sw:mission:{target_id}"
    if village_id is None:
        raise ValueError("missing building village")
    action = "vmedit" if can_manage else "ventry"
    return copy_text("attachments._back.text_03"), return_to or f"sw:{action}:{village_id}:buildings:{target_id}"


async def show_gallery(message, services, telegram_id, kind, target_id, filter_kind="all", cursor=0, *, return_to=None):
    """Show authorized attachments with pagination inside the target's media card.

    Retain the originating entity screen when a viewer enters the gallery.
    """
    page = await services.attachments.list_for_target(
        telegram_id=telegram_id, target_kind=kind, target_id=target_id, kind=filter_kind, cursor=cursor, limit=8
    )
    code = _code(kind)
    origin = _origin(message, kind, target_id, village_id=getattr(page, "village_id", None), return_to=return_to)
    rows = []
    for attachment in page.items:
        prefix = (
            copy_text("icons.extra_30")
            if attachment.is_main
            else copy_text("icons.image") if attachment.is_image else copy_text("icons.attachment")
        )
        rows.append([(f"{prefix} {attachment.file_name}"[:75], f"sw:file:{attachment.attachment_id}")])
    pages = []
    if cursor:
        pages.append(
            (
                copy_text("attachments.show_gallery.text_01"),
                f"sw:files:{code}:{target_id}:{filter_kind}:{max(0, cursor - 8)}",
            )
        )
    if page.has_more:
        pages.append(
            (
                copy_text("attachments.show_gallery.text_02"),
                f"sw:files:{code}:{target_id}:{filter_kind}:{page.next_cursor}",
            )
        )
    if pages:
        rows.append(pages)
    rows.append([(label, f"sw:files:{code}:{target_id}:{key}:0") for key, label in KINDS.items() if key != filter_kind])
    if page.can_manage:
        rows.append([(copy_text("attachments.show_gallery.text_03"), f"sw:fileadd:{code}:{target_id}")])
        if getattr(page, "pending_count", 0):
            rows.append([(copy_text("shinobipass.cancel_upload"), f"sw:filepending:{code}:{target_id}")])
    rows.append(
        [
            _back(
                kind,
                target_id,
                village_id=getattr(page, "village_id", None),
                can_manage=page.can_manage,
                return_to=origin,
            )
        ]
    )
    body = (
        copy_text("attachments.show_gallery.text_04") if page.items else copy_text("attachments.show_gallery.text_05")
    )
    if kind == "building":
        body += copy_text("attachments.show_gallery.text_06")
    elif kind == "mission":
        body = copy_text("attachments.show_gallery.text_07")
    body = card(
        copy_text("attachments.show_gallery.text_08", target_name=page.target_name),
        body,
        icon=copy_text("icons.attachment"),
    )
    async with entity_card(services, telegram_id, kind, target_id, return_callback=origin):
        await send(message, body, rows)


async def _file_card(message, services, telegram_id, attachment_id):
    """Display one attachment and the actions available to the current viewer."""
    attachment = await services.attachments.get(telegram_id=telegram_id, attachment_id=attachment_id)
    rows = [[(copy_text("attachments._file_card.text_01"), f"sw:fileget:{attachment_id}")]]
    if attachment.can_manage:
        if attachment.is_image and attachment.target_kind == "character" and not attachment.is_main:
            rows.append([(copy_text("attachments._file_card.text_02"), f"sw:filemain:{attachment_id}")])
        rows.append([(copy_text("attachments._file_card.text_03"), f"sw:filedelete:{attachment_id}")])
    body = copy_text("attachments._file_card.text_04", value=attachment.byte_size / 1024)
    if attachment.is_main:
        body += copy_text("attachments._file_card.text_05")
    if attachment.is_image:
        position, neighbors = await _image_navigation(services, telegram_id, attachment)
        if position:
            body += "\n" + position
        if neighbors:
            rows.insert(0, neighbors)
        rows.append(
            [
                (
                    copy_text("attachments._file_card.text_06"),
                    _gallery_callback(attachment.target_kind, attachment.target_id),
                )
            ]
        )
        await preview_card(
            message,
            services,
            telegram_id,
            attachment,
            card(attachment.file_name, body, icon=copy_text("icons.image")),
            rows,
        )
    else:
        rows.append(
            [
                (
                    copy_text("attachments._file_card.text_06"),
                    _gallery_callback(attachment.target_kind, attachment.target_id),
                )
            ]
        )
        async with entity_card(
            services,
            telegram_id,
            attachment.target_kind,
            attachment.target_id,
            return_callback=_origin(message, attachment.target_kind, attachment.target_id),
        ):
            await send(message, card(attachment.file_name, body, icon=copy_text("icons.attachment")), rows)


async def _image_navigation(services, telegram_id, attachment):
    """Resolve bounded gallery neighbors through freshly authorized image pages."""
    images, cursor = [], 0
    while len(images) < 20:
        page = await services.attachments.list_for_target(
            telegram_id=telegram_id,
            target_kind=attachment.target_kind,
            target_id=attachment.target_id,
            kind="image",
            cursor=cursor,
            limit=8,
        )
        images.extend(page.items)
        if not page.has_more or page.next_cursor is None or page.next_cursor <= cursor:
            break
        cursor = page.next_cursor
    identifiers = [image.attachment_id for image in images]
    if attachment.attachment_id not in identifiers:
        return "", []
    index = identifiers.index(attachment.attachment_id)
    rows = []
    if index:
        rows.append((copy_text("attachments._image_navigation.text_01"), f"sw:file:{identifiers[index - 1]}"))
    if index + 1 < len(identifiers):
        rows.append((copy_text("attachments._image_navigation.text_02"), f"sw:file:{identifiers[index + 1]}"))
    return copy_text("attachments._image_navigation.text_03", value=index + 1, value_2=len(identifiers)), rows


async def handle_attachment_callback(message, services, telegram_id, action, parts):
    """Keep all external IDs behind fresh attachment-service authorization."""
    if action not in ATTACHMENT_ACTIONS:
        return False
    if action == "gallery" and len(parts) == 2 and parts[0] == "b":
        kind, target_id = _target(*parts)
        await show_gallery(message, services, telegram_id, kind, target_id)
    elif action == "files" and len(parts) == 4 and parts[2] in KINDS:
        kind, target_id = _target(parts[0], parts[1])
        await show_gallery(message, services, telegram_id, kind, target_id, parts[2], version_number(parts[3]))
    elif action == "filepending" and len(parts) == 2:
        kind, target_id = _target(*parts)
        page = await services.attachments.list_for_target(
            telegram_id=telegram_id, target_kind=kind, target_id=target_id, limit=1
        )
        if not page.can_manage:
            raise AccessDeniedError(target_id, kind)
        await choose_state(
            message,
            services,
            telegram_id,
            "attachment_choice",
            {"target_kind": kind, "target_id": target_id},
            copy_text("shinobipass.cancel_upload_confirmation"),
            [(copy_text("shinobipass.confirm"), "cancel_pending"), (copy_text("common.back"), "cancel")],
            title=copy_text("shinobipass.cancel_upload"),
        )
    elif action == "fileadd" and len(parts) == 2:
        kind, target_id = _target(*parts)
        page = await services.attachments.list_for_target(
            telegram_id=telegram_id, target_kind=kind, target_id=target_id, limit=1
        )
        if not page.can_manage:
            raise AccessDeniedError(target_id, kind)
        origin = _origin(message, kind, target_id, village_id=getattr(page, "village_id", None))
        state = await state_set(
            services,
            telegram_id,
            "attachment_upload",
            {"target_kind": kind, "target_id": target_id, "return_to": origin, "choices": ["done"]},
        )
        async with entity_card(services, telegram_id, kind, target_id, return_callback=origin):
            await send(
                message,
                card(
                    copy_text("attachments.handle_attachment_callback.text_01"),
                    (
                        copy_text("attachments.handle_attachment_callback.text_02")
                        if kind == "mission"
                        else copy_text("attachments.handle_attachment_callback.text_03")
                    )
                    + copy_text("attachments.handle_attachment_callback.text_04"),
                    icon=copy_text("icons.attachment"),
                ),
                [[(copy_text("attachments.handle_attachment_callback.text_05"), token(state, 0))]],
            )
    elif action in {"file", "fileget", "filemain", "filedelete"} and len(parts) == 1:
        attachment_id = number(parts[0])
        if action == "fileget":
            await send_attachment(
                message, await services.attachments.download(telegram_id=telegram_id, attachment_id=attachment_id)
            )
        elif action == "filemain":
            await services.attachments.set_main(telegram_id=telegram_id, attachment_id=attachment_id)
            await _file_card(message, services, telegram_id, attachment_id)
        elif action == "filedelete":
            attachment = await services.attachments.get(telegram_id=telegram_id, attachment_id=attachment_id)
            if not attachment.can_manage:
                raise AccessDeniedError(attachment_id, "attachment")
            origin = _origin(message, attachment.target_kind, attachment.target_id)
            async with entity_card(
                services, telegram_id, attachment.target_kind, attachment.target_id, return_callback=origin
            ):
                await choose_state(
                    message,
                    services,
                    telegram_id,
                    "attachment_choice",
                    {
                        "attachment_id": attachment_id,
                        "target_kind": attachment.target_kind,
                        "target_id": attachment.target_id,
                        "return_to": origin,
                    },
                    copy_text("attachments.handle_attachment_callback.text_06", file_name=attachment.file_name),
                    [
                        (copy_text("attachments.handle_attachment_callback.text_07"), "delete"),
                        (copy_text("attachments.handle_attachment_callback.text_08"), "cancel"),
                    ],
                    title=copy_text("attachments.handle_attachment_callback.text_09"),
                )
        else:
            await _file_card(message, services, telegram_id, attachment_id)
    else:
        raise ValueError("invalid attachment callback")
    return True


async def choose_attachment(message, services, telegram_id, state, value):
    """Finish a collection or confirm a deletion using the persisted form revision."""
    data = state.payload
    if state.step == "attachment_choice" and value == "cancel_pending":
        await services.attachments.cancel_pending(
            telegram_id=telegram_id, target_kind=data["target_kind"], target_id=data["target_id"]
        )
    if state.step == "attachment_choice" and value == "delete":
        await services.attachments.delete(telegram_id=telegram_id, attachment_id=data["attachment_id"])
        await finish_review_input(services, telegram_id)
        with new_messages():
            await send(
                message,
                card(
                    copy_text("attachments.choose_attachment.text_01"),
                    copy_text("attachments.choose_attachment.text_02"),
                    icon=copy_text("icons.success"),
                ),
                [
                    [
                        (
                            copy_text("attachments._file_card.text_06"),
                            _gallery_callback(data["target_kind"], data["target_id"]),
                        )
                    ]
                ],
            )
        return
    await finish_review_input(services, telegram_id)
    await show_gallery(
        message,
        services,
        telegram_id,
        data["target_kind"],
        data["target_id"],
        return_to=data.get("return_to"),
    )


class _UploadBuffer(BytesIO):
    """Stop a Telegram download before it can exceed the application file limit."""

    def write(self, data):
        """Buffer a Telegram download chunk within the configured file-size limit."""
        if self.tell() + len(data) > MAX_DOCUMENT_BYTES:
            raise ApplicationValidationError(copy_text("attachments._UploadBuffer.write.text_01"))
        return super().write(data)


def _incoming_file(message):
    """Select the Telegram file metadata from a supported attachment message."""
    photos = getattr(message, "photo", None)
    if photos:
        return photos[-1], copy_text("attachments._incoming_file.text_01"), True
    for kind, extension in (
        ("document", "bin"),
        ("video", "mp4"),
        ("audio", "mp3"),
        ("voice", "ogg"),
        ("animation", "gif"),
        ("video_note", "mp4"),
        ("sticker", "webp"),
    ):
        uploaded = getattr(message, kind, None)
        if uploaded is not None:
            filename = getattr(uploaded, "file_name", None)
            return (
                uploaded,
                filename or copy_text("attachments._incoming_file.text_02", extension=extension),
                filename is None,
            )
    raise ApplicationValidationError(copy_text("attachments._incoming_file.text_03"))


async def handle_attachment_message(message, services, telegram_id, state):
    """Accept multiple independently idempotent files without leaving collection mode."""
    kind, target_id = state.payload["target_kind"], state.payload["target_id"]
    page = await services.attachments.list_for_target(
        telegram_id=telegram_id, target_kind=kind, target_id=target_id, limit=1
    )
    if not page.can_manage:
        raise AccessDeniedError(target_id, kind)
    if getattr(message, "text", None) == "Готово":
        await choose_attachment(message, services, telegram_id, state, "done")
        return True
    uploaded, filename, automatic_name = _incoming_file(message)
    if (getattr(uploaded, "file_size", None) or 0) > MAX_DOCUMENT_BYTES:
        raise ApplicationValidationError(copy_text("attachments._UploadBuffer.write.text_01"))
    buffer = _UploadBuffer()
    result = await message.bot.download(uploaded.file_id, destination=buffer)
    content = buffer.getvalue() or (result.getvalue() if isinstance(result, BytesIO) else b"")
    if automatic_name:
        stem, extension = filename.rsplit(".", 1)
        filename = f"{stem}_{sha256(content).hexdigest()[:10]}.{extension}"
    current = await services.conversations.get(telegram_id=telegram_id)
    if current is None or current.draft_id != state.draft_id or current.revision != state.revision:
        raise ConflictError(copy_text("attachments.handle_attachment_message.text_02"))
    # A resend in this collection must resume the existing reservation after a storage failure.
    scope = f"{message.chat.id}:{state.draft_id}:{state.revision}:{kind}:{target_id}:{filename}".encode()
    submission_key = sha256(scope + b"\x00" + content).hexdigest()
    try:
        attachment = await services.attachments.upload(
            telegram_id=telegram_id,
            target_kind=kind,
            target_id=target_id,
            content=content,
            filename=filename,
            submission_key=submission_key,
        )
    except DocumentStorageError:
        await send(
            message,
            card(
                copy_text("attachments.handle_attachment_message.text_03"),
                copy_text("attachments.handle_attachment_message.text_04"),
                icon=copy_text("icons.attachment"),
            ),
            [[(copy_text("attachments.handle_attachment_callback.text_05"), token(state, 0))]],
        )
        return True
    await send(
        message,
        card(
            copy_text("attachments.handle_attachment_message.text_06"),
            f"{attachment.file_name}\n\n"
            + (
                copy_text("attachments.handle_attachment_message.text_07")
                if kind == "mission"
                else copy_text("attachments.handle_attachment_message.text_08")
            ),
            icon=copy_text("icons.success"),
        ),
        [[(copy_text("attachments.handle_attachment_callback.text_05"), token(state, 0))]],
    )
    return True
