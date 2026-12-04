"""Serialize attachment metadata shared by player and administrator galleries."""

from sw_bot.modules.attachments.contracts import AttachmentView


def attachment_summary(item: AttachmentView) -> dict:
    """Expose attachment metadata without the underlying storage address."""
    return {
        "id": str(item.attachment_id),
        "name": item.file_name,
        "kind": "image" if item.is_image else "file",
        "is_main": item.is_main,
        "size": item.byte_size,
    }
