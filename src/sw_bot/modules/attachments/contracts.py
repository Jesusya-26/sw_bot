"""Provider-free attachment projections delivered after card authorization."""

# Projections intentionally expose the metadata needed by attachment cards and delivery.
# pylint: disable=too-many-instance-attributes

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

TargetKind = Literal["character", "building", "mission"]
AttachmentKind = Literal["all", "image", "file"]


@dataclass(frozen=True)
class AttachmentView:
    """Public metadata never contains private storage addresses or upload tokens."""

    attachment_id: int
    target_kind: TargetKind
    target_id: int
    file_name: str
    media_type: str
    byte_size: int
    is_image: bool
    is_main: bool
    created_at: datetime
    can_manage: bool


@dataclass(frozen=True)
class AttachmentPage:
    """Carry a page of visible metadata, navigation state and the target's main image."""

    items: tuple[AttachmentView, ...]
    has_more: bool
    next_cursor: int | None
    can_manage: bool
    main_attachment_id: int | None
    target_name: str
    village_id: int | None = None
    pending_count: int = 0


@dataclass(frozen=True)
class AttachmentDownload:
    """Pair access-checked attachment metadata with its verified bytes."""

    attachment: AttachmentView
    content: bytes
